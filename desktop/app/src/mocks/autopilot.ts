// Mock engine, CanonGraph 2.1 "Autopilot": earned autonomy (trust states, the activity feed and its
// exact undo, spot-checks and per-type calibration), domain packs + auto-schema, and tables with
// cell citations. Every shape here was captured from the real engine (a Harbor corpus + a CSV run
// through /api/v1/{activity,autonomy,spotcheck/*,schema/packs,schema/auto*,tables*}) — the values
// are this fixture's, the envelopes are the engine's.

import type { Proposal, Trust } from "../lib/types";
import * as E3 from "./engine3";
import { pluginScenario } from "./plugin";

type Ctx = E3.Ctx;

const now = () => Date.now();
const iso = (msAgo: number) => new Date(now() - msAgo).toISOString().replace("T", " ").slice(0, 19);
const MIN = 60_000;
const HOUR = 60 * MIN;

/** PURE. A small stable hash — the mock's "randomness" is a function of ids, so reloads agree. */
export function h(s: string): number {
  let x = 2166136261;
  for (let i = 0; i < s.length; i++) x = Math.imul(x ^ s.charCodeAt(i), 16777619);
  return x >>> 0;
}

let ready = false;
const empty = () => typeof location !== "undefined" && new URLSearchParams(location.search).get("scenario") === "empty";

// ---- trust ----------------------------------------------------------------------------------------

const TRUST = new Map<string, Trust>();
const EDGE_TRUST = new Map<string, Trust>();
const CONFIRMED_BY_CHECK = new Set<string>();

export function trustOf(id: string): Trust | null {
  if (id.startsWith("doc::")) return null;
  const t = TRUST.get(id);
  if (t) return t;
  const r = h(id) % 20;
  return r < 8 ? "tentative" : r < 15 ? "auto" : r < 19 ? "confirmed" : "agent";
}

export function edgeTrust(from: string, to: string, rel: string): Trust {
  const k = `${from}|${rel}|${to}`;
  const t = EDGE_TRUST.get(k);
  if (t) return t;
  const r = h(k) % 10;
  return r < 5 ? "tentative" : r < 8 ? "auto" : "confirmed";
}

// ---- the activity feed ------------------------------------------------------------------------------

interface Group {
  group_id: string;
  kind: string;
  title: string;
  counts: Record<string, number | string | null>;
  at: string;
  first_event_id: number;
  last_event_id: number;
  undoable: boolean;
  proposal_ids: string[];
  entity_ids: string[];
  undone?: boolean;
}

const FEED: Group[] = [];

function group(g: Omit<Group, "first_event_id" | "last_event_id">) {
  E3.bump(g.kind === "undo" ? "activity_undone" : "activity", {});
  const id = E3.H.head;
  FEED.push({ ...g, first_event_id: id - 3, last_event_id: id });
}

/** Build the fixture's story once: what the engine did with these twelve documents. */
export function init(ctx: Ctx) {
  if (ready) return;
  ready = true;
  if (empty() || !ctx.S.docs.length) return; // ?perf=N synthesizes a graph with no documents (the sweep found init throwing on doc(0))
  seedTables(ctx);
  const S = ctx.S;
  // a long-tail type auto-schema added on its own (budgeted, grounded, undoable)
  if (!ctx.topology.entities.some((e) => e.key === "parking_facility")) {
    ctx.topology.entities.push({ key: "parking_facility", label: "Parking facility", properties: ["name", "operator", "spaces"], resolution_keys: ["name"], description: "A named garage, lot or deck — e.g. Wacker Drive Garage, O'Hare Lot F." });
    const org = S.entities.find((e) => e.name === "Northwind Mobility");
    for (const [i, n] of ["Wacker Drive Garage", "O'Hare Lot F", "Union Station Deck"].entries()) {
      const id = `e_pf_${i}`;
      S.entities.push({ id, type: "parking_facility", name: n, props: { name: n, operator: "Northwind Mobility", spaces: String(400 + i * 350) } });
      TRUST.set(id, i === 0 ? "auto" : "tentative");
      if (org) S.relationships.push({ from: id, to: org.id, rel: "operated_by" });
    }
  }
  const docs = S.docs;
  const ents = S.entities;
  // Findings that passed every gate were written straight away (tentative/auto): with 2.1 the
  // queue holds only what needs a person. Keep conflicts, merges/aliases/extends and a few below
  // the gate pending; the rest become accepted, carrying the trust the engine gave them.
  let kept = 0;
  // ?queue=clear previews the caught-up state: everything decided or written on its own
  if (typeof location !== "undefined" && new URLSearchParams(location.search).get("queue") === "clear") {
    for (const p of S.proposals) if (p.status === "pending") {
      p.status = "accepted";
      p.auto_accepted = true;
    }
  }
  for (const p of S.proposals) {
    if (p.status !== "pending") continue;
    const k = p.change.kind;
    if (k !== "entity" && k !== "relationship") continue;
    if (p.reconcile?.verb === "conflict") continue;
    if (kept < 7 && h(p.proposal_id) % 3 === 0) {
      kept++;
      continue;
    }
    p.status = "accepted";
    (p as Proposal & { trust?: Trust }).trust = h(p.proposal_id) % 4 === 0 ? "auto" : "tentative";
    p.auto_accepted = true;
  }
  // A dated role change: "Chief Financial Officer (as of Q2 2026)" then "COO since July 2026" — a
  // history, not a conflict.
  const dana = ents.find((e) => e.name === "Dana Whitfield");
  if (dana) {
    TRUST.set(dana.id, "auto");
    const conflict = S.proposals.find((p) => p.change.entity_key === "Dana Whitfield" && p.reconcile?.verb === "conflict");
    if (conflict) {
      conflict.reconcile = {
        verb: "history",
        reason: "the two values are dated and do not overlap — a history (role), suggested rather than applied",
        conflicts: conflict.reconcile?.conflicts,
        history: { role: { previous: "Chief Financial Officer", current: "Chief Operating Officer", known_scope: { as_of: "2026-Q2", text: "Q2 2026" }, incoming_scope: { valid_from: "2026-07", text: "since July 2026" } } },
      } as Proposal["reconcile"];
    }
  }
  // …and a real disagreement with a value the engine added on its own: it re-opens that value.
  const reo = S.proposals.find((p) => p.status === "pending" && p.change.kind === "entity" && p.change.entity_key === "Priya Raman");
  if (reo) {
    reo.change = { ...reo.change, properties: { ...(reo.change.properties ?? {}), name: "Priya Raman", role: "Chief Product Officer" } };
    reo.reconcile = {
      verb: "conflict",
      reason: "this disagrees with what the project already holds for role — the value it disputes was accepted automatically, so this re-opens it",
      conflicts: { role: { known: "Chief Technology Officer", incoming: "Chief Product Officer" } },
      reopens: ["p_auto_priya_role"],
    } as Proposal["reconcile"];
  }
  const mk = (i: number) => ents[(i * 7) % ents.length];
  const pidsFor = (docId: string, n: number) => S.proposals.filter((p) => p.status === "accepted" && p.evidence.some((e) => e.doc_id === docId)).slice(0, n).map((p) => p.proposal_id);
  const doc = (i: number) => docs[i % docs.length];
  // oldest first; the feed reverses
  group({ group_id: `x:${doc(0).doc_id}:4012`, kind: "extract", title: `Added 31 facts from ${doc(0).name} (6 auto · 25 tentative) · 3 need you`, counts: { findings: 34, auto_accepted: 31, auto: 6, tentative: 25, upgraded: 0, need_review: 3, reopened: 0 }, at: iso(26 * HOUR), undoable: true, proposal_ids: pidsFor(doc(0).doc_id, 6), entity_ids: [mk(1).id, mk(2).id] });
  group({ group_id: `x:${doc(1).doc_id}:4051`, kind: "extract", title: `Added 18 tentative facts from ${doc(1).name} · 2 need you`, counts: { findings: 20, auto_accepted: 18, auto: 0, tentative: 18, need_review: 2 }, at: iso(25 * HOUR), undoable: true, proposal_ids: pidsFor(doc(1).doc_id, 4), entity_ids: [mk(3).id] });
  group({ group_id: "agent:4077", kind: "agent", title: "claude-code wrote 4 facts directly", counts: { facts: 4 }, at: iso(22 * HOUR), undoable: true, proposal_ids: [], entity_ids: [mk(5).id] });
  group({ group_id: "review:4090", kind: "review", title: "You reviewed 6 findings · 5 accepted · 1 rejected", counts: { accepted: 5, rejected: 1 }, at: iso(20 * HOUR), undoable: true, proposal_ids: [], entity_ids: [] });
  group({ group_id: "spotcheck:4101", kind: "spotcheck", title: "Spot-checked 12 findings · 11 right · 1 wrong", counts: { right: 11, wrong: 1, unsure: 0 }, at: iso(19 * HOUR), undoable: false, proposal_ids: [], entity_ids: [] });
  group({ group_id: "policy:4102", kind: "policy", title: "person entities now accept automatically — measured precision lower bound 0.91 over 32 spot-checks", counts: { cause: "promotion", type: "person", kind: "entity" }, at: iso(19 * HOUR - 2 * MIN), undoable: false, proposal_ids: [], entity_ids: [] });
  group({ group_id: `x:${doc(2).doc_id}:4140`, kind: "extract", title: `Added 22 facts from ${doc(2).name} (9 auto · 13 tentative) · 4 tentative facts now confirmed by the policy · 2 need you · 1 unreviewed fact re-opened`, counts: { findings: 25, auto_accepted: 22, auto: 9, tentative: 13, upgraded: 4, need_review: 2, reopened: 1 }, at: iso(6 * HOUR), undoable: true, proposal_ids: pidsFor(doc(2).doc_id, 5), entity_ids: [mk(4).id] });
  group({ group_id: `x:${doc(6).doc_id}:4188`, kind: "extract", title: `Added 38 facts from ${doc(6).name} (11 auto · 27 tentative) · 4 need you`, counts: { findings: 42, auto_accepted: 38, auto: 11, tentative: 27, upgraded: 2, need_review: 4, reopened: 0 }, at: iso(47 * MIN), undoable: true, proposal_ids: pidsFor(doc(6).doc_id, 8), entity_ids: [mk(6).id, mk(8).id] });
  group({ group_id: "sweep:4196", kind: "sweep", title: "7 tentative facts now confirmed by the policy — a second independent source agreed", counts: { upgraded: 7, auto_accepted: 7 }, at: iso(31 * MIN), undoable: true, proposal_ids: [], entity_ids: [] });
}

export function activity(ctx: Ctx, since: number | null, limit: number) {
  init(ctx);
  let gs = FEED.slice();
  if (since != null) gs = gs.filter((g) => g.last_event_id > since);
  gs = gs.slice(-limit);
  const entries = gs.reverse().map((g) => ({
    group_id: g.group_id,
    kind: g.kind,
    title: g.title,
    counts: g.counts,
    at: g.at,
    first_event_id: g.first_event_id,
    last_event_id: g.last_event_id,
    event_ids: [g.first_event_id, g.last_event_id],
    undo: { available: g.undoable && !g.undone, event_ids: g.undone ? [] : [g.first_event_id, g.last_event_id], proposal_ids: g.undone ? [] : g.proposal_ids },
  }));
  return { entries, head: E3.H.head, count: entries.length };
}

export function undo(ctx: Ctx, gid: string) {
  init(ctx);
  const g = FEED.find((x) => x.group_id === gid);
  if (!g) ctx.fail(400, { error: `no activity group '${gid}'` });
  if (!["extract", "sweep", "review", "agent"].includes(g!.kind)) ctx.fail(400, { error: `a ${g!.kind} entry has nothing to undo` });
  if (g!.undone) return { group_id: gid, undone: 0, proposal_ids: [], reason: "nothing in this group is still in the graph" };
  g!.undone = true;
  for (const pid of g!.proposal_ids) {
    const p = ctx.S.proposals.find((x) => x.proposal_id === pid);
    if (p) {
      p.status = "pending";
      p.auto_accepted = false;
      E3.bump("proposal_reopened", { proposal: pid });
    }
  }
  const n = g!.proposal_ids.length;
  group({ group_id: `undo:${E3.H.head + 1}`, kind: "undo", title: `Undid: ${g!.title} · ${n} finding${n === 1 ? "" : "s"} back in review`, counts: { proposals: n }, at: iso(0), undoable: false, proposal_ids: [], entity_ids: [] });
  return { group_id: gid, undone: n * 3 + 1, proposal_ids: g!.proposal_ids };
}

// ---- autonomy + spot-checks -----------------------------------------------------------------------

interface Stat { right: number; wrong: number; unsure: number; mode: "off" | "earning" | "on"; override: "review" | "trust" | null }
const STATS = new Map<string, Stat>();
const BAR = 0.9;

/** Wilson lower bound (one-sided, z = 1.645) — the engine's own gate, in miniature. */
export function wilson(right: number, n: number, z = 1.645): number {
  if (!n) return 0;
  const p = right / n;
  const d = 1 + (z * z) / n;
  const c = p + (z * z) / (2 * n);
  const m = z * Math.sqrt((p * (1 - p)) / n + (z * z) / (4 * n * n));
  return Math.max(0, (c - m) / d);
}

function stat(kind: string, type: string): Stat {
  const k = `${kind}:${type}`;
  let s = STATS.get(k);
  if (!s) {
    const seed: Record<string, [number, number, number, Stat["mode"]]> = {
      "entity:person": [30, 2, 1, "on"],
      "entity:organization": [14, 1, 0, "earning"],
      "entity:technology": [6, 0, 1, "earning"],
      "entity:metric": [3, 2, 0, "earning"],
      "relationship:works_at": [9, 1, 0, "earning"],
    };
    const [r, w, u, m] = empty() ? [0, 0, 0, "earning" as const] : (seed[k] ?? [0, 0, 0, "earning" as const]);
    s = { right: r, wrong: w, unsure: u, mode: m, override: null };
    STATS.set(k, s);
  }
  return s;
}

function stratum(ctx: Ctx, kind: "entity" | "relationship", type: string) {
  const s = stat(kind, type);
  const n = s.right + s.wrong;
  const lower = wilson(s.right, n);
  const effective = s.override === "review" ? "off" : s.override === "trust" ? "on" : s.mode;
  let need = 0;
  if (effective === "earning") {
    for (need = 0; need < 400; need++) if (n + need >= 20 && wilson(s.right + need, n + need) >= BAR) break;
  }
  const findings = { pending: 0, tentative: 0, auto: 0, agent: 0, confirmed: 0, rejected: 0 };
  if (kind === "entity") {
    for (const e of ctx.S.entities.filter((x) => x.type === type)) findings[trustOf(e.id) ?? "auto"]++;
    for (const p of ctx.S.proposals) if (p.change.kind === "entity" && p.change.entity_type === type) {
      if (p.status === "pending") findings.pending++;
      if (p.status === "rejected") findings.rejected++;
    }
  } else {
    for (const r of ctx.S.relationships.filter((x) => x.rel === type)) findings[edgeTrust(r.from, r.to, r.rel)]++;
  }
  return {
    kind, type, mode: s.mode, override: s.override, effective,
    right: s.right, wrong: s.wrong, unsure: s.unsure, n, precision: n ? s.right / n : null, lower,
    effective_n: n, pooled_right: 0, pooled_wrong: 0, pooled_memories: 0,
    findings, spotcheck_eligible: Math.max(0, findings.tentative + findings.auto - n), answers_to_promotion: need,
  };
}

export function autonomy(ctx: Ctx) {
  init(ctx);
  const types = [...new Set(ctx.S.entities.map((e) => e.type))].sort();
  const rels = [...new Set(ctx.S.relationships.map((r) => r.rel))].sort();
  return {
    enabled: true, bar: BAR, min_n: 20, z: 1.645, local_min: 5, prior_strength: 30, pooling: true, on_threshold: 0.95, default_mode: "earning",
    strata: [...types.map((t) => stratum(ctx, "entity", t)), ...rels.map((t) => stratum(ctx, "relationship", t))],
    transitions: empty() ? [] : [{ kind: "entity", type: "person", cause: "promotion", mode: "on", previous: "earning", override: null, stats: { n: 32, right: 30, wrong: 2, lower: 0.91 }, actor: "policy", at: iso(19 * HOUR), event_id: 4102 }],
  };
}

const ANSWERED = new Set<string>();

function sentence(text: string, i: number, len: number) {
  let a = Math.max(text.lastIndexOf(". ", i) + 2, text.lastIndexOf("\n", i) + 1, 0);
  if (a > i) a = 0;
  let b = text.indexOf(". ", i + len);
  b = b < 0 ? text.length : b + 1;
  return { a, b };
}

export function nextChecks(ctx: Ctx, n: number) {
  init(ctx);
  if (empty()) return { cards: [], count: 0 };
  const cards: unknown[] = [];
  const byType = new Map<string, typeof ctx.S.entities>();
  for (const e of ctx.S.entities) {
    if (trustOf(e.id) === "confirmed" || ANSWERED.has(e.id)) continue;
    if (!byType.has(e.type)) byType.set(e.type, []);
    byType.get(e.type)!.push(e);
  }
  // stratified: round-robin over types, fewest answers first — the ENGINE picks, not the user
  const order = [...byType.keys()].sort((a, b) => (stat("entity", a).right + stat("entity", a).wrong) - (stat("entity", b).right + stat("entity", b).wrong) || a.localeCompare(b));
  let round = 0;
  while (cards.length < n && round < 20) {
    for (const t of order) {
      const pool = byType.get(t)!.sort((a, b) => h(a.id) - h(b.id));
      const e = pool[round];
      if (!e || cards.length >= n) continue;
      const d = ctx.S.docs.find((x) => x.text.includes(e.name));
      if (!d) continue;
      const i = d.text.indexOf(e.name);
      const { a, b } = sentence(d.text, i, e.name.length);
      const prop = Object.entries(e.props).find(([k]) => k !== "name");
      const tl = t.replace(/_/g, " ");
      const claim = `${e.name} is ${/^[aeiou]/.test(tl) ? "an" : "a"} ${tl}.` + (prop ? ` ${e.name}'s ${prop[0].replace(/_/g, " ")} is ${prop[1]}.` : "");
      cards.push({
        id: `sc:${e.id}`, proposal_id: e.id, kind: "entity", type: t, claim,
        change: { kind: "entity", entity_type: t, entity_key: e.name, properties: prop ? { name: e.name, [prop[0]]: prop[1] } : { name: e.name } },
        quote: d.text.slice(a, b).trim(), context_before: d.text.slice(Math.max(0, a - 120), a), context_after: d.text.slice(b, b + 160),
        doc_id: d.doc_id, status: trustOf(e.id) ?? "auto", score: 0.9 + (h(e.id) % 90) / 1000, extractor: "gliner2", question: "Does the quote say this?",
      });
    }
    round++;
  }
  return { cards, count: cards.length };
}

export function answerCheck(ctx: Ctx, id: string, verdict: string) {
  init(ctx);
  if (!["right", "wrong", "unsure"].includes(verdict)) ctx.fail(400, { error: "verdict must be one of ('right', 'wrong', 'unsure')" });
  const eid = id.startsWith("sc:") ? id.slice(3) : id;
  const e = ctx.S.entities.find((x) => x.id === eid);
  if (!e) ctx.fail(400, { error: "that card is not one the engine is serving — spot-checks answer the engine's sample, they cannot choose it" });
  if (ANSWERED.has(eid)) return { recorded: false, already_answered: true, proposal_id: eid, verdict };
  ANSWERED.add(eid);
  const s = stat("entity", e!.type);
  const before = s.mode;
  if (verdict === "right") s.right++;
  else if (verdict === "wrong") s.wrong++;
  else s.unsure++;
  const n = s.right + s.wrong;
  const lower = wilson(s.right, n);
  const transitions: unknown[] = [];
  if (s.mode === "earning" && n >= 20 && lower >= BAR) {
    s.mode = "on";
    transitions.push({ kind: "entity", type: e!.type, mode: "on", previous: before, cause: "promotion" });
  } else if (s.mode === "on" && lower < BAR) {
    s.mode = "earning";
    transitions.push({ kind: "entity", type: e!.type, mode: "earning", previous: before, cause: "demotion" });
  }
  let effect = "recorded";
  if (verdict === "right") {
    TRUST.set(eid, "confirmed");
    CONFIRMED_BY_CHECK.add(eid);
    effect = "confirmed";
  } else if (verdict === "wrong") {
    effect = "undone_and_rejected";
  }
  E3.bump("spotcheck_answered", { entity: eid });
  const last = FEED[FEED.length - 1];
  if (last?.kind === "spotcheck" && last.group_id === "spotcheck:live") {
    const c = last.counts as Record<string, number>;
    c[verdict] = (c[verdict] ?? 0) + 1;
    const tot = (c.right ?? 0) + (c.wrong ?? 0) + (c.unsure ?? 0);
    last.title = `Spot-checked ${tot} finding${tot === 1 ? "" : "s"} · ${c.right ?? 0} right · ${c.wrong ?? 0} wrong` + (c.unsure ? ` · ${c.unsure} unsure` : "");
    last.last_event_id = E3.H.head;
    last.at = iso(0);
  } else {
    FEED.push({ group_id: "spotcheck:live", kind: "spotcheck", title: `Spot-checked 1 finding · ${verdict === "right" ? 1 : 0} right · ${verdict === "wrong" ? 1 : 0} wrong` + (verdict === "unsure" ? " · 1 unsure" : ""), counts: { right: +(verdict === "right"), wrong: +(verdict === "wrong"), unsure: +(verdict === "unsure") }, at: iso(0), first_event_id: E3.H.head, last_event_id: E3.H.head, undoable: false, proposal_ids: [], entity_ids: [] });
  }
  if (transitions.length) group({ group_id: `policy:${E3.H.head + 1}`, kind: "policy", title: `${e!.type} entities now accept automatically — measured precision lower bound ${lower.toFixed(2)} over ${n} spot-checks`, counts: { cause: "promotion" }, at: iso(0), undoable: false, proposal_ids: [], entity_ids: [] });
  return { recorded: true, proposal_id: eid, verdict, effect, policy: { ...stratum(ctx, "entity", e!.type), wilson: lower, lower }, transitions, swept: null };
}

export function override(ctx: Ctx, kind: string, type: string, mode: "review" | "trust" | null) {
  const s = stat(kind, type);
  s.override = mode;
  group({ group_id: `policy:${E3.H.head + 1}`, kind: "policy", title: `${type} ${kind}s set to ${mode ?? "automatic (override cleared)"} by you`, counts: { cause: "override" }, at: iso(0), undoable: false, proposal_ids: [], entity_ids: [] });
  return { kind, type, override: mode };
}

// ---- packs + auto-schema --------------------------------------------------------------------------

const PACKS = [
  { pack: "deals", label: "Projects & finance", summary: "Projects, funds and risks — for diligence, investing and finance work.", types: ["deal", "fund", "risk"] },
  { pack: "legal", label: "Legal & contracts", summary: "Contracts, clauses, obligations and deadlines, and who is party to them.", types: ["contract", "clause", "obligation", "deadline"] },
  { pack: "personal", label: "Personal", summary: "Goals, habits, health and trips — for a personal project.", types: ["goal", "habit", "health_condition", "trip"] },
  { pack: "product", label: "Product", summary: "Products, features, releases and customer feedback.", types: ["product", "feature", "release", "feedback"] },
  { pack: "research", label: "Research", summary: "Papers, claims, methods and results — and the datasets they are evaluated on.", types: ["paper", "claim", "method", "result"] },
  { pack: "software", label: "Software", summary: "Repositories, services, APIs, modules, bugs, pull requests and technologies.", types: ["repository", "service", "api_endpoint", "module", "bug", "pull_request", "technology"] },
];
const PACK_STATE = new Map<string, string>(empty() ? [] : [["deals", "active"], ["product", "active"]]);
const AUTO_LOG: { change_id: number; kind: string; summary: string; reason: string; at: string; applied: boolean; undoable: boolean; undone?: boolean }[] = empty()
  ? []
  : [
      { change_id: 212, kind: "property_promoted", summary: "property:organization.hq", reason: "property:organization.hq — recurring undeclared properties organization.hq on 9 entities / 4 documents", at: iso(5 * HOUR), applied: true, undoable: true },
      { change_id: 208, kind: "type_added", summary: "added type 'parking_facility'", reason: "long-tail type: 'garage' ×14 spans across 5 documents (e.g. Wacker Drive Garage, O'Hare Lot F, Union Station Deck)", at: iso(20 * HOUR), applied: true, undoable: true },
      { change_id: 204, kind: "pack_enable", summary: "pack:enable:product", reason: "pack:enable:product — 4 types, 3 relations (product ×17, feature ×9, release ×5)", at: iso(25 * HOUR), applied: true, undoable: true },
      { change_id: 203, kind: "pack_enable", summary: "pack:enable:deals", reason: "pack:enable:deals — 3 types, 2 relations (deal ×6, risk ×16)", at: iso(26 * HOUR), applied: true, undoable: true },
    ];
const AUTO_TYPES = empty() ? [] : [{ type: "parking_facility", change_id: 208, at: iso(20 * HOUR), reason: AUTO_LOG[1]?.reason ?? null }];

export function packsList() {
  return {
    packs: PACKS.map((p) => ({ ...p, status: PACK_STATE.get(p.pack) ?? "inactive" })),
    auto_activated: [...PACK_STATE].filter(([, s]) => s === "active").map(([k]) => k),
    budget: 3,
  };
}

export function setPack(name: string, enabled: boolean) {
  const p = PACKS.find((x) => x.pack === name);
  if (!p) return { error: `no pack '${name}'`, code: "unknown_pack" };
  const cur = PACK_STATE.get(name) ?? "inactive";
  if (enabled && cur === "active") return { error: `the ${p.label} pack is already active`, code: "no_change" };
  if (!enabled && cur !== "active") return { error: `the ${p.label} pack is not active`, code: "no_change" };
  PACK_STATE.set(name, enabled ? "active" : "disabled");
  E3.bump("schema_changed", {});
  const cid = 300 + AUTO_LOG.length;
  AUTO_LOG.unshift({ change_id: cid, kind: enabled ? "pack_enable" : "pack_disable", summary: `pack:${enabled ? "enable" : "disable"}:${name}`, reason: enabled ? `pack:enable:${name} — ${p.types.length} types (enabled explicitly)` : `pack:disable:${name} — ${p.types.length} types retired (data kept)`, at: iso(0), applied: true, undoable: true });
  return { applied: true, change_ids: [cid], actor: "you", summary: `${enabled ? "enabled" : "disabled"} the ${p.label} pack` };
}

export function autoActivity() {
  return { activity: AUTO_LOG.filter((a) => !a.undone), auto_types: AUTO_TYPES, budget: 8 };
}

export function autoUndo(changeId: number) {
  const a = AUTO_LOG.find((x) => x.change_id === changeId);
  if (!a || a.undone) return { error: "nothing to undo", code: "no_change" };
  a.undone = true;
  if (a.kind === "pack_enable") PACK_STATE.set(a.summary.split(":")[2], "disabled");
  if (a.kind === "type_added") AUTO_TYPES.splice(0, AUTO_TYPES.length, ...AUTO_TYPES.filter((t) => t.change_id !== changeId));
  E3.bump("schema_changed", {});
  return { applied: true, change_ids: [changeId + 1000], undoes: changeId, summary: `undid ${a.summary}` };
}

export function autoPlan() {
  const plan: Record<string, unknown> = {};
  for (const p of PACKS) {
    const st = PACK_STATE.get(p.pack) ?? "inactive";
    if (p.pack === "deals") plan[p.pack] = { status: st, detected: true, signal_docs: ["Northwind CIM 2026.pdf", "Q2 board deck.pdf", "SOW — Phase 1 diligence.pdf", "Commercial DD — Ostrander.pdf"], signal_sources: 4, grounding: { ok: true, grounded_types: ["deal", "risk"], types: { deal: { spans: 6, documents: 3, examples: ["Project Beacon", "Series C 2023"] }, fund: { spans: 2, documents: 1, examples: ["Halvard Fund IV"] }, risk: { spans: 16, documents: 5, examples: ["customer concentration", "single-region hosting"] } }, chunks: 40, threshold: 0.85 }, decision: "activated: deal and risk grounded across 3+ documents" };
    else if (p.pack === "product") plan[p.pack] = { status: st, detected: true, signal_docs: ["Management presentation.pptx", "Architecture overview.md", "Tech DD findings.docx"], signal_sources: 3, grounding: { ok: true, grounded_types: ["product", "feature", "release"], types: { product: { spans: 17, documents: 6, examples: ["Northwind Gate", "Northwind Pay"] }, feature: { spans: 9, documents: 3, examples: ["plate recognition"] }, release: { spans: 5, documents: 2, examples: ["Gate 4.2"] } }, chunks: 40, threshold: 0.85 }, decision: "activated" };
    else if (p.pack === "software") plan[p.pack] = { status: st, detected: true, signal_docs: ["Architecture overview.md", "Tech DD findings.docx"], signal_sources: 2, grounding: { ok: false, grounded_types: ["technology"], types: { technology: { spans: 22, documents: 5, examples: ["PostgreSQL", "Kafka", "Airflow"] }, service: { spans: 3, documents: 1, examples: ["billing service"] }, api_endpoint: { spans: 0, documents: 0, examples: [] } }, chunks: 30, threshold: 0.85 }, decision: "grounded 1 of the pack's types (needs 2)" };
    else plan[p.pack] = { status: st, detected: false, signal_docs: [], signal_sources: 0, decision: "no signal" };
  }
  const why = [
    { kind: "type", name: "charging_station", reason: "long-tail type", mined_spans: 12, mined_documents: 3, examples: ["Wacker EV Hub", "O'Hare Level 2", "Union Station Fast"] },
  ];
  return { why, dry_run: true, candidates: [], apply: [], chunks: 212, documents: 12, budget: { limit: 8, used: AUTO_TYPES.length, left: 8 - AUTO_TYPES.length }, property_proposals: [], seconds: 0.4, packs: { plan: { packs: plan, activate: [], budget: { limit: 3, used: 2, left: 1 } }, applied: [] }, property_promotions: [] };
}

// ---- tables -----------------------------------------------------------------------------------------

interface MockTable {
  sql_name: string;
  table_id: string;
  doc_id: string;
  title: string;
  sheet: string | null;
  page: number | null;
  columns: { label: string; name: string; type: string; unit: string | null }[];
  rows: unknown[][];
  /** [row][col] → [char_start, char_end] in the document text */
  spans: [number, number][][];
  /** CG 3.0 workbook extras: the sheet range, the caption, each row's kind (total / section) */
  range?: string;
  caption?: string;
  kinds?: (string | null)[];
}

/** CG 3.0: the mock workbook's sheets — a hidden tab and a tab that could not be fully read, so the
 * Library's sheet list shows both states. Fictional, like every fixture here. */
const SHEETS: Record<string, { name: string; state: string; rows: number; tables: number; error?: string }[]> = {
  "Org chart.xlsx": [
    { name: "Headcount", state: "visible", rows: 6, tables: 1 },
    { name: "Cost savings", state: "visible", rows: 11, tables: 1 },
    { name: "Workings", state: "hidden", rows: 4, tables: 0 },
    { name: "Archive", state: "visible", rows: 0, tables: 0, error: "XMLSyntaxError: the sheet's XML ends early" },
  ],
};
const TABLES: MockTable[] = [];

function seedTables(ctx: Ctx) {
  const specs: { doc: string; title: string; sheet: string | null; page: number | null; cols: [string, string, string | null][]; rows: unknown[][]; range?: string; caption?: string; kinds?: (string | null)[] }[] = [
    {
      doc: "Commercial DD — Ostrander.pdf", title: "Top customers by ARR", sheet: null, page: 14,
      cols: [["customer", "TEXT", null], ["segment", "TEXT", null], ["arr_usd", "INTEGER", "USD"], ["contract_end", "DATE", null], ["renewal_risk", "TEXT", null]],
      rows: [["City of Aldermoor", "Municipal", 4820000, "2027-06-30", "high"], ["Brightwater Airports", "Enterprise", 3150000, "2028-01-31", "low"], ["Redfern County", "Municipal", 1940000, "2026-12-31", "medium"], ["Kestrel Payments", "Partner", 1210000, "2027-09-30", "low"], ["Union Station Parking", "Enterprise", 990000, "2027-03-31", "medium"], ["Lakeshore Health", "Enterprise", 760000, "2026-11-30", "high"], ["Wacker Drive Garage", "Mid-market", 415000, "2027-02-28", "low"], ["Harbor Point Retail", "Mid-market", 388000, "2026-10-31", "medium"]],
    },
    {
      doc: "Q2 board deck.pdf", title: "KPI summary — Q2 2026", sheet: null, page: 7,
      cols: [["metric", "TEXT", null], ["q1_2026", "REAL", null], ["q2_2026", "REAL", null], ["unit", "TEXT", null]],
      rows: [["Net revenue retention", 114, 118, "%"], ["Gross margin", 69, 71, "%"], ["Customer count", 612, 640, "count"], ["CAC payback", 21, 19, "months"], ["R&D spend", 26, 24, "% of revenue"], ["Open critical vulnerabilities", 11, 7, "count"]],
    },
    {
      doc: "Org chart.xlsx", title: "Headcount by team", sheet: "Headcount", page: null,
      cols: [["team", "TEXT", null], ["lead", "TEXT", null], ["headcount", "INTEGER", null], ["open_roles", "INTEGER", null]],
      rows: [["Platform", "Priya Raman", 61, 6], ["Billing", "Tomas Lindqvist", 14, 2], ["Sales", "Owen Castellanos", 38, 4], ["Finance", "Sofia Novak", 9, 1], ["Customer success", "Dana Whitfield", 22, 3]],
      range: "A1:D6",
    },
    {
      doc: "Org chart.xlsx", title: "Cost savings plan", sheet: "Cost savings", page: null, range: "A3:E14", caption: "Cost savings programme — FY27",
      cols: [["action", "TEXT", null], ["phase", "TEXT", null], ["status", "TEXT", null], ["annual_saving", "INTEGER", "$"], ["section", "TEXT", null]],
      rows: [["Phase 1", null, null, null, "Phase 1"], ["Consolidate cloud accounts", "Phase 1", "Committed", 240000, "Phase 1"], ["Cancel unused seats", "Phase 1", "Pending", 85000, "Phase 1"], [null, null, null, 325000, "Phase 1"], ["Phase 2", null, null, null, "Phase 2"], ["Merge regional teams", "Phase 2", "Committed", 410000, "Phase 2"], ["Sublet second floor", "Phase 2", "Identified", 120000, "Phase 2"], [null, null, null, 530000, "Phase 2"], ["Total programme", null, null, 855000, "Phase 2"]],
      kinds: ["section", null, null, "total", "section", null, null, "total", "total"],
    },
  ];
  for (const sp of specs) {
    const d = ctx.S.docs.find((x) => x.doc_id === sp.doc);
    if (!d) continue;
    // the table as the extractor saw it, appended to the document text so a cell citation is a
    // real span a person can be shown
    let text = `\n\n${sp.title}\n` + sp.cols.map((c) => c[0]).join(" | ") + "\n";
    const base = d.text.length;
    const spans: [number, number][][] = [];
    for (const r of sp.rows) {
      const rowSpans: [number, number][] = [];
      // the engine flattens a table row to "col: value | col: value" text for search
      r.forEach((v, j) => {
        const s = v == null ? "" : String(v);
        text += `${sp.cols[j][0]}: `;
        const at = base + text.length;
        rowSpans.push([at, at + s.length]);
        text += s + (j < r.length - 1 ? " | " : "\n");
      });
      spans.push(rowSpans);
    }
    d.text += text;
    // …and it is searchable as its own chunk, the way the engine chunks a table
    const hdr = text.indexOf(sp.cols[0][0] + " | ");
    const cs = base + hdr;
    d.chunks.push({ chunk_id: `chunk:${sp.doc}:table:${d.chunks.length}`, start: cs, end: base + text.length, text: d.text.slice(cs, base + text.length).trim(), page: sp.page, heading_path: sp.title, entities: [] });
    const slug = sp.title.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, "").slice(0, 28);
    TABLES.push({
      sql_name: `xt_${slug}_${(h(sp.doc) % 0xffffff).toString(16).padStart(6, "0")}`,
      table_id: (h(sp.title) >>> 0).toString(16).padStart(16, "0").slice(0, 16),
      doc_id: sp.doc, title: sp.title, sheet: sp.sheet, page: sp.page,
      columns: sp.cols.map(([name, type, unit]) => ({ label: name, name, type, unit })),
      rows: sp.rows, spans, range: sp.range, caption: sp.caption, kinds: sp.kinds,
    });
  }
}

function cite(t: MockTable, ri: number, ci: number) {
  const [a, b] = t.spans[ri][ci];
  // a workbook cell is named the way a spreadsheet names it ("Cost savings!D5")
  const letter = t.sheet ? String.fromCharCode(65 + ci) : String(ci + 1);
  const cell = t.sheet ? `${t.sheet}!${letter}${ri + 2}` : `row ${ri + 2}, ${t.columns[ci].name}`;
  return { table: t.sql_name, row: ri + 1, column: t.columns[ci].name, doc_id: t.doc_id, document_version_id: `docver:${t.doc_id}:v1`, sheet: t.sheet, page: t.page, src_row: ri + 2, src_col: letter, char_start: a, char_end: b, raw: String(t.rows[ri][ci]), cell };
}

export function tablesList(ctx: Ctx, docId: string | null) {
  init(ctx);
  return {
    tables: TABLES.filter((t) => !docId || t.doc_id === docId).map((t) => ({
      sql_name: t.sql_name, table_id: t.table_id, doc_id: t.doc_id, document_version_id: `docver:${t.doc_id}:v1`, source: t.doc_id, title: t.title, sheet: t.sheet, page: t.page, header_row: 1,
      columns: t.columns, row_count: t.rows.length, truncated: false, preview: t.rows.slice(0, 5).map((r, i) => [i + 1, ...r]),
      ...(t.range ? { range: t.range, caption: t.caption ?? null, hidden: false, totals: (t.kinds ?? []).filter((k) => k === "total").length, sections: (t.kinds ?? []).filter((k) => k === "section").length } : {}),
    })),
  };
}

/** CG 3.0: GET /api/v1/tables/sheets — a workbook's sheets and its tables. */
export function tablesSheets(ctx: Ctx, docId: string | null) {
  init(ctx);
  const id = docId ?? "";
  return { doc_id: id, sheets: SHEETS[id] ?? [], tables: tablesList(ctx, id).tables };
}

export function tablesQuery(ctx: Ctx, sql: string, limit?: number) {
  init(ctx);
  const m = /from\s+"?([a-z0-9_]+)"?/i.exec(sql);
  const t = TABLES.find((x) => x.sql_name === m?.[1]);
  if (!/^\s*select\b/i.test(sql)) ctx.fail(400, { error: "only a single SELECT is allowed", reason: "not_select" });
  if (!t) ctx.fail(400, { error: `no such table: ${m?.[1] ?? "?"}`, reason: "unknown_table" });
  const lim = Number(/limit\s+(\d+)/i.exec(sql)?.[1] ?? limit ?? 500);
  const withKind = !!t!.kinds;
  const rows = t!.rows.slice(0, lim).map((r, ri) => ({ values: [ri + 1, ...r, ...(withKind ? [t!.kinds![ri] ?? null] : [])], citations: r.flatMap((v, ci) => (v == null ? [] : [cite(t!, ri, ci)])), cited_cells: r.length }));
  return { sql, columns: ["_row", ...t!.columns.map((c) => c.name), ...(withKind ? ["_kind"] : [])], rows, tables: [t!.sql_name], lineage: null, truncated: false };
}

const NUMERIC = /\b(total|sum|average|avg|mean|how many|how much|count|largest|biggest|highest|most|smallest|lowest|least|top)\b/i;

/** A numeric/aggregate question one of the tables answers — the deterministic mapper in miniature. */
export function tableResultFor(ctx: Ctx, question: string) {
  init(ctx);
  if (!NUMERIC.test(question)) return null;
  const q = question.toLowerCase();
  const t = /arr|revenue|customer|renewal/.test(q) ? TABLES.find((x) => x.title.startsWith("Top customers")) : /headcount|team|engineer|role/.test(q) ? TABLES.find((x) => x.title.startsWith("Headcount")) : null;
  if (!t) return null;
  const numIdx = t.columns.findIndex((c) => c.type === "INTEGER" || c.type === "REAL");
  const byIdx = t.columns.findIndex((c) => /segment|team/.test(c.name));
  if (/\bby\b|per|each/.test(q) && byIdx >= 0) {
    const groups = new Map<string, { sum: number; rows: number[] }>();
    t.rows.forEach((r, i) => {
      const k = String(r[byIdx]);
      const g = groups.get(k) ?? { sum: 0, rows: [] };
      g.sum += Number(r[numIdx]);
      g.rows.push(i);
      groups.set(k, g);
    });
    const sorted = [...groups].sort((a, b) => b[1].sum - a[1].sum);
    const col = t.columns[numIdx].name;
    return {
      question, answer: `Total ${col} by ${t.columns[byIdx].name}: ` + sorted.map(([k, g]) => `${k}: ${g.sum.toLocaleString("en-US")}`).join("; ") + ` (table: ${t.title}).`,
      sql: `SELECT "${t.columns[byIdx].name}", SUM("${col}") AS "total_${col}" FROM "${t.sql_name}" GROUP BY "${t.columns[byIdx].name}" ORDER BY "total_${col}" DESC`,
      table: t.sql_name, title: t.title, columns: [t.columns[byIdx].name, `total_${col}`],
      rows: sorted.map(([k, g]) => ({ values: [k, g.sum], citations: g.rows.map((ri) => cite(t, ri, numIdx)) })),
      lineage: null, basis: "deterministic",
    };
  }
  const idx = t.rows.map((_, i) => i).sort((a, b) => Number(t.rows[b][numIdx]) - Number(t.rows[a][numIdx]));
  const top = idx.slice(0, /top|largest|biggest|highest|most/.test(q) ? 5 : idx.length);
  const col = t.columns[numIdx].name;
  const total = t.rows.reduce((s, r) => s + Number(r[numIdx]), 0);
  if (/total|sum|how much/.test(q)) {
    return { question, answer: `Total ${col}: ${total.toLocaleString("en-US")} across ${t.rows.length} rows (table: ${t.title}).`, sql: `SELECT SUM("${col}") AS "total_${col}" FROM "${t.sql_name}"`, table: t.sql_name, title: t.title, columns: [`total_${col}`], rows: [{ values: [total], citations: t.rows.map((_, ri) => cite(t, ri, numIdx)) }], lineage: null, basis: "deterministic" };
  }
  return {
    question, answer: `Highest ${col}: ` + top.map((i) => `${t.rows[i][0]} (${Number(t.rows[i][numIdx]).toLocaleString("en-US")})`).join(", ") + ` (table: ${t.title}).`,
    sql: `SELECT "${t.columns[0].name}", "${col}" FROM "${t.sql_name}" ORDER BY "${col}" DESC LIMIT ${top.length}`,
    table: t.sql_name, title: t.title, columns: [t.columns[0].name, col],
    rows: top.map((i) => ({ values: [t.rows[i][0], t.rows[i][numIdx]], citations: [cite(t, i, 0), cite(t, i, numIdx)] })),
    lineage: null, basis: "deterministic",
  };
}

/** Dataset nodes: one per extracted table, the way the engine's `tabular/graph.py` projects them. */
export function datasetNodes(ctx: Ctx) {
  init(ctx);
  return TABLES.map((t) => ({
    id: `dataset:${t.table_id}`, type: "dataset", key: `name=${t.title.toLowerCase()}`, label: t.title,
    props: { name: t.title, columns: t.columns.map((c) => c.name).join(", "), row_count: String(t.rows.length), source_document: t.doc_id, sql_table: t.sql_name },
    degree: 1, trust: "agent" as Trust,
  }));
}

// ---- describe_entity: trust, per-property trust, histories, open properties ---------------------------

export function decorateDossier(ctx: Ctx, d: Record<string, unknown> & { entity_id: string; name: string; properties: Record<string, unknown>; evidence: { doc_id: string }[] }) {
  init(ctx);
  const t = trustOf(d.entity_id);
  const docs = new Set(d.evidence.map((e) => e.doc_id));
  const property_trust: Record<string, unknown> = {};
  for (const k of Object.keys(d.properties)) {
    if (k === "name") continue;
    const r = h(d.entity_id + k) % 6;
    property_trust[k] = { trust: r < 2 ? "tentative" : r < 5 ? (t === "confirmed" ? "confirmed" : "auto") : "confirmed", independent_sources: Math.max(1, Math.min(docs.size, 1 + (r % 3))) };
  }
  const out: Record<string, unknown> = { ...d, trust: t, property_trust, undeclared_properties: [] };
  if (d.name === "Dana Whitfield") {
    // the graph last wrote the undated CFO; the dated history says COO since July is current
    out.properties = { ...d.properties, role: "Chief Financial Officer" };
    out.current_by_date = { role: "Chief Operating Officer" };
    property_trust.role = { trust: "auto", independent_sources: 2, time_scope: { valid_from: "2026-07", text: "since July 2026" } };
    out.property_history = {
      role: [
        { value: "Chief Financial Officer", current: false, trust: "confirmed", time_scope: { as_of: "2026-Q2", text: "Q2 2026" }, doc_ids: ["Org chart.xlsx", "Q2 board deck.pdf"] },
        { value: "Chief Operating Officer", current: true, trust: "auto", time_scope: { valid_from: "2026-07", text: "since July 2026" }, doc_ids: ["Customer call — Brightwater.md", "Interview notes — P. Raman.docx"] },
      ],
    };
  }
  if (d.entity_id.startsWith("e_org_")) {
    // open properties: values kept on the entity whose keys the type does not declare
    const extra: Record<string, unknown> = { employees: String(200 + (h(d.name) % 900)) };
    if (h(d.name) % 2) extra.ticker = "NWM";
    out.properties = { ...(out.properties as Record<string, unknown>), ...extra };
    out.undeclared_properties = Object.keys(extra).sort();
  }
  return out;
}

// ---- needs_you: the engine's per-row reason (canongraph/autonomy/needs.py) ----------------------------

const NEEDS_ORDER = ["conflict", "reopened", "history", "merge_or_alias", "schema", "changes_value", "vetoed", "coref_unverified", "undone", "endpoint_pending", "shape", "below_gate", "waiting_scorer", "type_off", "single_source", "model_finding", "agent_proposal"];

export function needsYou(p: Proposal): Proposal["needs_you"] {
  if (p.status !== "pending") return null;
  const n = (category: string, reason: string) => ({ category, reason, rank: NEEDS_ORDER.indexOf(category) });
  const k = p.change.kind;
  const verb = p.reconcile?.verb;
  if (k === "merge" || k === "alias" || p.origin === "duplicate") return n("merge_or_alias", "merging or aliasing identities is always a person's call");
  if (k === "extend" || k === "schema_change" || p.origin === "drift") return n("schema", "a change to the project's shape is always a person's call");
  if (verb === "history") return n("history", "dated values suggest a change over time — record it as history or apply it; never picked for you");
  if (verb === "conflict" && p.reconcile?.reopens?.length) return n("reopened", "it disagrees with a value only the engine vouched for (added automatically) — that value is back with you too");
  if (verb === "conflict") return n("conflict", "it disagrees with a value a person stands behind — a disagreement is a person's call");
  if (p.basis === "model_extracted") return n("model_finding", "proposed by the local model's filling pass — never written unseen");
  const r = h(p.proposal_id) % 5;
  if (k === "relationship" && r === 0) return n("endpoint_pending", "an endpoint is not in the graph yet — accept it first");
  if (r === 1) return n("below_gate", "the extractor read the same span as more than one type");
  if (r === 2) return n("coref_unverified", "the quote refers to it (“she”, “the company”) rather than naming it — resolved by a rule, which has not earned automatic acceptance");
  return n("single_source", `only one independent source so far — ${k} '${p.change.entity_type ?? p.change.rel_key ?? "?"}' is still earning autonomy`);
}

// ---- gaps + contradictions --------------------------------------------------------------------------

export function gaps(ctx: Ctx) {
  init(ctx);
  if (empty()) return { gaps: [], gaps_total: 0, gaps_returned: 0, capped: false, notes: [] };
  const orgs = ctx.S.entities.filter((e) => e.type === "organization");
  const rows = orgs.filter((e) => !e.props.hq).slice(0, 4).map((e) => ({
    entity_type: "organization", key: `name=${e.name.toLowerCase()}`, name: e.name, entity_id: e.id, degree: 3, filled_properties: Object.keys(e.props).length,
    missing: [{ kind: "property", attribute: "hq", direction: null, peers_with: 9, peers_total: 11, rate: 0.82, source: "inferred", evidence: "9/11 comparable organization peers have a `hq` property; this one does not" }],
  }));
  return { gaps: rows, gaps_total: rows.length, gaps_returned: rows.length, capped: false, notes: [] };
}

export function contradictions(ctx: Ctx) {
  init(ctx);
  if (empty()) return { contradictions: [], contradiction_count: 0, total: 0, truncated: false };
  const rows = [
    { entity_type: "person", natural_key: "name=dana whitfield", name: "Dana Whitfield", property: "role", values: [{ value: "Chief Financial Officer", time_scope: { as_of: "2026-Q2", text: "Q2 2026" } }, { value: "Chief Operating Officer", time_scope: { valid_from: "2026-07", text: "since July 2026" } }], source_count: 4, gap_days: 41, reason: "two sources disagree on a single-valued property", history: true, history_note: "dated and ordered: Chief Financial Officer (Q2 2026) then Chief Operating Officer (since July 2026) — a change over time, not a disagreement" },
    { entity_type: "person", natural_key: "name=priya raman", name: "Priya Raman", property: "role", values: [{ value: "Chief Technology Officer" }, { value: "Chief Product Officer" }], source_count: 3, gap_days: 12, reason: "two sources disagree on a single-valued property" },
  ];
  return { contradictions: rows, contradiction_count: rows.length, total: rows.length, truncated: false };
}

// ---- context pack (the engine builds it; the mock mirrors its shape) ------------------------------------

export function contextPack(ctx: Ctx, question: string, maxTokens = 2000, markdown = true) {
  init(ctx);
  const res = ctx.search(question, 8) as { passages: { text: string; doc_id?: string | null; source?: string | null; page?: number | null; heading_path?: string | null; mentions?: { id: string; name: string; type?: string | null; trust?: Trust | null }[] }[] };
  const tok = (s: string) => Math.ceil(s.length / 3);
  let used = 60;
  const sources: unknown[] = [];
  const cut: string[] = [];
  res.passages.forEach((p, i) => {
    const t = tok(p.text);
    if (used + t > maxTokens * 0.55) cut.push(`source [${i + 1}]`);
    else {
      used += t;
      sources.push({ n: i + 1, doc_id: p.doc_id, document: p.source ?? p.doc_id, page: p.page ?? null, heading: p.heading_path ?? null, text: p.text, truncated: false, mentions: p.mentions ?? [] });
    }
  });
  const counts = new Map<string, number[]>();
  res.passages.forEach((p, i) => (p.mentions ?? []).forEach((m) => counts.set(m.id, [...(counts.get(m.id) ?? []), i + 1])));
  const facts: unknown[] = [];
  for (const [id, srcs] of [...counts].sort((a, b) => b[1].length - a[1].length)) {
    const e = ctx.S.entities.find((x) => x.id === id);
    if (!e) continue;
    const props = Object.entries(e.props).filter(([k]) => k !== "name").slice(0, 3).map(([key, value]) => ({ key, value, trust: trustOf(id), time_scope: null, contested: false }));
    const cost = 20 + props.length * 12;
    if (used + cost > maxTokens) {
      cut.push(`fact ${e.name}`);
      continue;
    }
    used += cost;
    facts.push({ id, name: e.name, type: e.type, trust: trustOf(id), properties: props, related: [], sources: srcs.slice(0, 5) });
    if (facts.length >= 8) break;
  }
  const pack = { topic: question, memory: ctx.S.active, generated_at: new Date().toISOString(), answer: null, answer_reason: "local model off", table: tableResultFor(ctx, question), facts, sources, budget_tokens: maxTokens, cut, tokens: used };
  if (!markdown) return { format: "json", pack };
  const md = [
    `# Context pack — ${question}`, "",
    `> From the CanonGraph project **${ctx.S.active}**. Every statement cites a numbered source below; quotes are verbatim.`, "",
    "## Key facts", "",
    ...(facts as { name: string; type: string; trust: string; properties: { key: string; value: unknown }[]; sources: number[] }[]).flatMap((f) => [`- **${f.name}** (${f.type}, ${f.trust}) ${f.sources.map((n) => `[${n}]`).join("")}`, ...f.properties.map((p) => `  - ${p.key}: ${String(p.value)}`)]),
    "", "## Sources", "",
    ...(sources as { n: number; document: string; text: string }[]).flatMap((s) => [`[${s.n}] ${s.document}`, `> ${s.text.slice(0, 400)}`, ""]),
    cut.length ? `*Cut to fit ${maxTokens} tokens: ${cut.join(", ")}.*` : "",
  ].join("\n");
  return { format: "markdown", pack, markdown: md };
}

// ---- one-click client wiring ---------------------------------------------------------------------------

const cliMissing = () => typeof location !== "undefined" && new URLSearchParams(location.search).get("cli") === "missing";
const WIRED: Record<string, { wired: boolean; profile: string | null; via_plugin?: boolean; stale?: boolean }> = {
  claude_code: pluginScenario ? { wired: true, profile: null, via_plugin: true } : { wired: false, profile: null },
  claude_desktop: { wired: false, profile: null },
  codex: { wired: true, profile: "default", stale: true },
  cursor: { wired: false, profile: null },
};
const PATHS: Record<string, string> = {
  claude_code: "/Users/demo/.claude.json",
  claude_desktop: "/Users/demo/Library/Application Support/Claude/claude_desktop_config.json",
  codex: "/Users/demo/.codex/config.toml",
  cursor: "/Users/demo/.cursor/mcp.json",
};

const LAUNCHER = "/Users/demo/Library/Application Support/CanonGraph/bin/canongraph-mcp";

/** The Claude Code integration preview (mock): what the app would write, or remove. */
export function claudeCodePlan(action: string, apply: boolean) {
  const installed = !!WIRED.claude_code?.wired && !WIRED.claude_code?.via_plugin;
  const skills = ["capture", "recall", "setup", "context-init", "manage-memory", "componentize", "reuse", "component-audit"];
  const changes = action === "uninstall"
    ? [...skills.map((s) => ({ path: `/Users/demo/.claude/skills/canongraph-${s}`, change: "remove", what: `skill /canongraph-${s}` })),
       { path: "/Users/demo/.claude/settings.json", change: "update", what: "remove CanonGraph's hook entries (others kept)" },
       { path: "/Users/demo/.claude.json", change: "update", what: "remove the `canongraph` MCP server (others kept)" }]
    : [...skills.map((s) => ({ path: `/Users/demo/.claude/skills/canongraph-${s}`, change: installed ? "unchanged" : "create", what: `skill /canongraph-${s}` })),
       { path: "/Users/demo/.claude/settings.json", change: installed ? "unchanged" : "update", what: "hooks: PreCompact, SessionEnd, SessionStart, Stop" },
       { path: "/Users/demo/.claude.json", change: installed ? "unchanged" : "update", what: "MCP server `canongraph` → the app's launcher" }];
  if (apply && action === "uninstall") WIRED.claude_code = { wired: false, profile: null };
  return { action, changes, installed, plugin_conflict: !!WIRED.claude_code?.via_plugin, done: apply || undefined };
}

export function connectStatus() {
  const cmd = cliMissing() ? null : LAUNCHER;
  return {
    command: cmd, command_found: !!cmd, command_kind: cmd ? "app" : null, install: "Open the CanonGraph app once — it installs the connector AI tools start",
    clients: Object.entries(WIRED).map(([client, w]) => ({ client, ...w, state: w.via_plugin || (w.wired && !w.stale) ? "connected" : w.wired ? "stale" : "not_connected", reason: w.wired && w.stale ? "pinned_project" : null, command: w.wired ? cmd : null, config_path: PATHS[client], command_ok: w.wired && !!cmd, ...(client === "claude_code" ? { integration: { installed: w.wired, up_to_date: w.wired, plugin_conflict: false } } : {}) })),
  };
}

export function connect(ctx: Ctx, client: string, memory: string) {
  if (!(client in WIRED)) ctx.fail(400, { error: `'client' must be one of ${Object.keys(WIRED).sort()}` });
  if (WIRED[client].via_plugin) return { client, memory, written: false, via_plugin: true, note: "already connected: the CanonGraph plugin registers the server in Claude Code; a second registration would start two servers" };
  if (cliMissing()) ctx.fail(409, { error: "the CanonGraph app's MCP launcher is missing — open the CanonGraph app once (it installs the launcher), then connect again", reason: "cli_missing" });
  WIRED[client] = { wired: true, profile: null };
  return { client, memory, written: true, config_path: PATHS[client], command: LAUNCHER, command_kind: "app", args: ["serve"], backup: PATHS[client] + ".bak-20260101-000000", restart: "quit and reopen the app to load the new connection" };
}
