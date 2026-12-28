// Mock engine, Phase 3a–5b: the change log, background extraction, the living schema, bulk
// decisions, the answer route, the conductor, memory admin and the embeddings migration. Shapes
// were taken from the real engine (see e2e/real.mjs) except /answer and /conductor, which follow
// the Phase 5b contract.
//
// It operates on the mock transport's state through a small interface so transport.ts stays the
// single owner of that state.

import * as PIC from "./picture";
import type { Proposal } from "../lib/types";

export interface Ctx {
  S: {
    entities: { id: string; type: string; name: string; props: Record<string, unknown> }[];
    relationships: { from: string; to: string; rel: string }[];
    docs: { doc_id: string; name: string; text: string; pages: number; chunks: { chunk_id: string; start: number; end: number; text: string; page: number | null; heading_path: string; entities: string[] }[]; links: string[] }[];
    proposals: Proposal[];
    active: string;
    memoriesExtra: { name: string; entities: number; relationships: number; documents: number }[];
  };
  topology: { vertical: string; entities: { key: string; label: string; properties: string[]; resolution_keys: string[]; description?: string; enums?: Record<string, string[]>; single_valued?: string[] }[]; relationships: { key: string; rel_type: string; from: string; to: string; description?: string; properties?: string[] }[]; metrics?: unknown[]; queries?: unknown[] };
  fail: (status: number, body: Record<string, unknown>) => never;
  llmReady: () => boolean;
  search: (query: string, topK: number) => { passages: { text: string; doc_id?: string | null }[] } & Record<string, unknown>;
}

// ---- the change log -----------------------------------------------------------------------------

export interface LogEntry {
  id: number;
  kind: string;
  entity?: string;
  doc?: string;
  proposal?: string;
  rel?: [string, string, string];
}

export const LOG: LogEntry[] = [];
export const H = { head: 4000 };

export function bump(kind: string, x: Omit<LogEntry, "id" | "kind"> = {}) {
  H.head++;
  LOG.push({ id: H.head, kind, ...x });
  if (LOG.length > 3000) LOG.shift();
}

export function changes(since: number) {
  if (since === H.head) return { head: H.head, since, changed: false, full_refresh: false, entity_ids: [], relationships: [], doc_ids: [], proposal_ids: [], kinds: {} };
  if (since > H.head || (LOG.length && since < LOG[0].id - 1)) {
    return { head: H.head, since, changed: true, full_refresh: true, entity_ids: [], relationships: [], doc_ids: [], proposal_ids: [], kinds: {} };
  }
  const ev = LOG.filter((e) => e.id > since);
  const uniq = <T>(xs: (T | undefined)[]) => [...new Set(xs.filter((x): x is T => x !== undefined))];
  const kinds: Record<string, number> = {};
  for (const e of ev) kinds[e.kind] = (kinds[e.kind] ?? 0) + 1;
  return {
    head: H.head,
    since,
    changed: ev.length > 0,
    full_refresh: false,
    entity_ids: uniq(ev.map((e) => e.entity)),
    relationships: ev.filter((e) => e.rel).map((e) => e.rel!),
    doc_ids: uniq(ev.map((e) => e.doc)),
    proposal_ids: uniq(ev.map((e) => e.proposal)),
    kinds,
  };
}

// ---- background extraction ------------------------------------------------------------------------

export interface Job {
  doc_id: string;
  state: "queued" | "running" | "done" | "failed" | "skipped" | "none";
  requested_at: string;
  started_at: string | null;
  finished_at: string | null;
  reason: string | null;
  proposals: number;
  auto_accepted: number;
  failed: number;
}

export const JOBS = new Map<string, Job>();
let nextFree = 0;

/** Queue one document; jobs run one at a time, ~1.8 s each, like the engine's single worker. */
export function queueExtraction(ctx: Ctx, docId: string, onDone: (job: Job) => void) {
  const now = Date.now();
  const skip = !PIC.on && /notes|transcript/i.test(docId);
  const job: Job = { doc_id: docId, state: "queued", requested_at: new Date(now).toISOString(), started_at: null, finished_at: null, reason: null, proposals: 0, auto_accepted: 0, failed: 0 };
  JOBS.set(docId, job);
  const start = Math.max(now + 500, nextFree);
  const dur = skip ? 300 : 1800;
  nextFree = start + dur;
  setTimeout(() => {
    job.state = "running";
    job.started_at = new Date().toISOString();
  }, start - now);
  setTimeout(() => {
    job.finished_at = new Date().toISOString();
    if (skip) {
      job.state = "skipped";
      job.reason = "the extraction model is not installed — see Settings → AI";
    } else {
      job.state = "done";
      onDone(job);
    }
    bump("extraction_finished", { doc: docId });
    void ctx;
  }, start - now + dur);
}

export function extractionStatus(ctx: Ctx, docId: string | null) {
  for (const d of ctx.S.docs) {
    if (!JOBS.has(d.doc_id)) {
      const n = ctx.S.proposals.filter((p) => p.evidence?.some((e) => e.doc_id === d.doc_id)).length;
      const auto = ctx.S.proposals.filter((p) => p.auto_accepted && p.evidence?.some((e) => e.doc_id === d.doc_id)).length;
      JOBS.set(d.doc_id, { doc_id: d.doc_id, state: "done", requested_at: "2026-09-20T09:00:00Z", started_at: "2026-09-20T09:00:01Z", finished_at: "2026-09-20T09:00:03Z", reason: null, proposals: n, auto_accepted: auto, failed: 0 });
    }
  }
  const docs = [...JOBS.values()].filter((j) => (!docId || j.doc_id === docId) && ctx.S.docs.some((d) => d.doc_id === j.doc_id));
  const counts = { queued: 0, running: 0, done: 0, failed: 0, skipped: 0, none: 0 } as Record<string, number>;
  for (const j of docs) counts[j.state]++;
  const pending = counts.queued + counts.running;
  return { enabled: true, mode: "background", idle: pending === 0, pending, counts, documents: docs };
}

// ---- documents --------------------------------------------------------------------------------------

const KIND: Record<string, [string, string]> = {
  pdf: ["pdf", "application/pdf"],
  md: ["markdown", "text/markdown"],
  txt: ["text", "text/plain"],
  docx: ["docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"],
  pptx: ["pptx", "application/vnd.openxmlformats-officedocument.presentationml.presentation"],
  xlsx: ["xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"],
};

export function docExtras(ctx: Ctx, docId: string, pages: number) {
  const ext = (docId.split(".").pop() || "").toLowerCase();
  const [kind, mime] = KIND[ext] ?? ["text", "text/plain"];
  const rows = ctx.S.proposals.filter((p) => p.evidence?.some((e) => e.doc_id === docId));
  const f = { pending: 0, accepted: 0, rejected: 0, total: rows.length };
  for (const p of rows) f[p.status as "pending" | "accepted" | "rejected"]++;
  const job = extractionStatus(ctx, docId).documents[0];
  return {
    kind,
    mime,
    page_count: ["pdf", "pptx", "docx"].includes(ext) ? pages : null,
    parser: ext === "pdf" ? "pypdf" : "stdlib-text",
    findings: f,
    extraction: job ? { state: job.state, reason: job.reason } : { state: "none", reason: null },
  };
}

// ---- proposals: quotes, conflict evidence, advice ------------------------------------------------------

function quoteOf(ctx: Ctx, docId: string, a?: number, b?: number) {
  const d = ctx.S.docs.find((x) => x.doc_id === docId);
  if (!d || typeof a !== "number" || typeof b !== "number") return undefined;
  return d.text.slice(a, b);
}

function sentenceAround(ctx: Ctx, docId: string, needle: string) {
  const d = ctx.S.docs.find((x) => x.doc_id === docId);
  if (!d) return null;
  const i = d.text.indexOf(needle);
  if (i < 0) return null;
  let a = Math.max(d.text.lastIndexOf(". ", i) + 2, d.text.lastIndexOf("\n", i) + 1, 0);
  let b = d.text.indexOf(".", i + needle.length);
  b = b < 0 ? d.text.length : b + 1;
  if (a > i) a = i;
  return { doc_id: docId, chunk_id: d.chunks[0]?.chunk_id, char_start: a, char_end: b, quote: d.text.slice(a, b) };
}

export function decorateProposal(ctx: Ctx, p: Proposal): Proposal {
  const evidence = (p.evidence ?? []).map((e) => ({ ...e, quote: e.quote ?? quoteOf(ctx, e.doc_id, e.char_start, e.char_end) }));
  const out: Proposal = { ...p, evidence };
  if (out.score == null) out.score = typeof p.confidence === "number" ? p.confidence : p.change.kind === "entity" ? 0.62 + ((p.proposal_id.length * 37) % 37) / 100 : 0.9 + ((p.proposal_id.length * 13) % 9) / 100;
  if (p.change.kind === "entity" && p.status === "pending" && p.confidence == null) out.confidence = Math.min(0.999, out.score ?? 0.8);
  // A slice of findings read by the local model rather than the bundled extractor.
  if (!out.basis && p.change.kind === "relationship" && p.proposal_id.charCodeAt(p.proposal_id.length - 1) % 3 === 0) {
    out.basis = "model_extracted";
    out.rationale = "Found by the local model; basis model_extracted";
  }
  const r = p.reconcile;
  if ((r?.verb === "conflict" || r?.verb === "history") && r.conflicts) {
    const name = String(p.change.entity_key ?? "");
    const known = ctx.S.docs.map((d) => sentenceAround(ctx, d.doc_id, `${name} serves as`) ?? sentenceAround(ctx, d.doc_id, `${name}, Chief`) ?? sentenceAround(ctx, d.doc_id, `${name} reports`)).filter((x): x is NonNullable<typeof x> => !!x).slice(0, 2);
    const conflicts = Object.fromEntries(
      Object.entries(r.conflicts).map(([k, c]) => [k, { ...c, known_evidence: known, incoming_evidence: evidence }]),
    );
    out.reconcile = { ...r, conflicts };
    if (name === "Dana Whitfield") out.advice = {
      verdict: "likely_update",
      explanation: "The customer call (12 September) describes a reorganisation in July; the documents that say Chief Financial Officer predate it. This reads as a genuine role change rather than an extraction error — accepting keeps the CFO value on record as history.",
      question: "property_conflict",
      property: "role",
      values: ["Chief Financial Officer", "Chief Operating Officer"],
      quotes: [
        { side: "a", verified: true, quote: "serves as Chief Financial Officer" },
        { side: "b", verified: true, quote: "moved into the Chief Operating Officer role in August" },
      ],
      model_id: "qwen3.5-4b-q4km",
      advisory: true,
      count: 1,
    } as Proposal["advice"];
  }
  return out;
}

// ---- search: engine-side mentions + matched terms -----------------------------------------------------

const STOP = new Set("a an and are as at be but by do for from has have how in is it of on or that the their this to was were what when where which who why with about does did can could our we you your".split(" "));

export function decoratePassage<T extends { text: string; mentions?: { id: string; name: string; type?: string | null }[] }>(ctx: Ctx, p: T, query: string) {
  const text = p.text;
  const lower = text.toLowerCase();
  const mentions = (p.mentions ?? [])
    .map((m, i) => {
      const spans: [number, number][] = [];
      let from = 0;
      for (;;) {
        const k = lower.indexOf(m.name.toLowerCase(), from);
        if (k < 0) break;
        spans.push([k, k + m.name.length]);
        from = k + m.name.length;
      }
      return { ...m, source: i % 4 === 3 ? "linked" : "evidence", spans };
    })
    .filter((m) => m.spans.length);
  const matched_terms: { term: string; start: number; end: number }[] = [];
  for (const t of query.toLowerCase().split(/[^a-z0-9]+/).filter((x) => x.length > 2 && !STOP.has(x))) {
    const re = new RegExp(`\\b${t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\\w*`, "gi");
    for (const m of text.matchAll(re)) matched_terms.push({ term: t, start: m.index ?? 0, end: (m.index ?? 0) + m[0].length });
  }
  matched_terms.sort((a, b) => a.start - b.start);
  return { ...p, mentions, matched_terms };
}

// ---- the answer route (Phase 5b contract) --------------------------------------------------------------

export function answer(ctx: Ctx, query: string, topK: number) {
  const res = ctx.search(query, topK) as { passages: { text: string }[]; graph?: unknown; reranked?: boolean };
  if (!ctx.llmReady()) {
    return { answer: null, reason: "no local model is running", passages: res.passages, graph: res.graph, reranked: res.reranked, timings: { retrieve_ms: 88 } };
  }
  if (PIC.on) {
    const sentences = PIC.answer(res.passages as { doc_id?: string; page?: number | null }[]);
    return { answer: { sentences, insufficient: !sentences.length, model_id: "qwen3.5-4b-q4km" }, passages: res.passages, graph: res.graph, reranked: res.reranked, timings: {} };
  }
  const firstSentence = (t: string) => (t.replace(/^#+[^\n]*\n+/, "").match(/[^.!?]+[.!?]/)?.[0] ?? t.slice(0, 160)).trim();
  const ps = res.passages.slice(0, 3);
  const sentences = ps.map((p, i) => ({ text: firstSentence(p.text), citations: [i + 1], grounded: true }));
  if (ps.length >= 2) {
    sentences.splice(1, 0, {
      text: `Taken together, ${ps.length} documents point the same way.`,
      citations: [1, 2],
      grounded: true,
    });
    sentences.push({ text: "This likely means the risk is concentrated in a small team.", citations: [], grounded: false });
  }
  return {
    answer: ps.length ? { sentences, insufficient: false, model_id: "qwen3.5-4b-q4km" } : { sentences: [], insufficient: true, model_id: "qwen3.5-4b-q4km" },
    passages: res.passages,
    graph: res.graph,
    reranked: res.reranked,
    timings: { search_ms: 91, model_ms: 1840, check_ms: 1, total_ms: 1932 },
  };
}

// ---- the living schema ---------------------------------------------------------------------------------

interface SType {
  key: string;
  label: string;
  description: string | null;
  retired: boolean;
  resolution_keys: string[];
  properties: { name: string; type: string }[];
}
interface SRel {
  key: string;
  from: string;
  to: string;
  rel_type: string;
  description: string | null;
  properties: string[];
}
interface Hist {
  change_id: number;
  kind: string;
  at: string;
  actor: string;
  reason: string | null;
  undoes: number | null;
  applied: boolean;
  skipped_reason: string | null;
  summary: string;
  inverse: { op: string; params: Record<string, unknown> } | null;
}

let SCH: { types: SType[]; rels: SRel[]; history: Hist[] } | null = null;

function sch(ctx: Ctx) {
  if (!SCH) {
    SCH = {
      types: ctx.topology.entities.map((e) => ({ key: e.key, label: e.label, description: e.description ?? null, retired: false, resolution_keys: e.resolution_keys, properties: e.properties.map((n) => ({ name: n, type: n === "value" ? "STRING" : "STRING" })) })),
      rels: ctx.topology.relationships.map((r) => ({ key: r.key, from: r.from, to: r.to, rel_type: r.rel_type, description: r.description ?? null, properties: r.properties ?? [] })),
      history: [
        { change_id: 12, kind: "topology_set", at: "2026-09-12T09:00:00Z", actor: "system:bootstrap", reason: "first open: schema moved into the event log", undoes: null, applied: true, skipped_reason: null, summary: `topology set (${ctx.topology.entities.length} types)`, inverse: null },
      ],
    };
  }
  return SCH;
}

function hash(s: string) {
  let h = 0x811c9dc5;
  for (let i = 0; i < s.length; i++) h = Math.imul(h ^ s.charCodeAt(i), 0x01000193);
  return (h >>> 0).toString(16).padStart(8, "0") + (Math.imul(h, 31) >>> 0).toString(16).padStart(8, "0");
}

export function schemaView(ctx: Ctx) {
  const s = sch(ctx);
  const byType = new Map<string, number>();
  for (const e of ctx.S.entities) byType.set(e.type, (byType.get(e.type) ?? 0) + 1);
  const byRel = new Map<string, number>();
  for (const r of ctx.S.relationships) byRel.set(r.rel, (byRel.get(r.rel) ?? 0) + 1);
  const t = (x: SType) => ({
    key: x.key,
    label: x.label,
    description: x.description,
    retired: x.retired,
    type_id: x.key,
    resolution_keys: x.resolution_keys,
    count: byType.get(x.key) ?? 0,
    properties: x.properties.map((p) => ({ name: p.name, type: p.type, identity: x.resolution_keys.includes(p.name), count: ctx.S.entities.filter((e) => e.type === x.key && e.props[p.name] != null).length })),
  });
  return {
    vertical: ctx.topology.vertical,
    fingerprint: hash(String(H.head)),
    head_event_id: H.head,
    types: s.types.filter((x) => !x.retired).map(t),
    relationships: s.rels.map((r) => ({ ...r, count: byRel.get(r.key) ?? 0, touches_retired: s.types.some((x) => x.retired && (x.key === r.from || x.key === r.to)) })),
    retired_types: s.types.filter((x) => x.retired).map(t),
    history: s.history.map(({ inverse: _i, ...h }) => h),
  };
}

export function topologyView(ctx: Ctx) {
  const v = schemaView(ctx);
  return {
    vertical: v.vertical,
    entities: v.types.map((x) => ({ key: x.key, label: x.label, properties: x.properties.map((p) => p.name), resolution_keys: x.resolution_keys, description: x.description ?? undefined, count: x.count, enums: ctx.topology.entities.find((e) => e.key === x.key)?.enums })),
    relationships: v.relationships.map((r) => ({ key: r.key, rel_type: r.rel_type, from: r.from, to: r.to, properties: r.properties, description: r.description ?? undefined, count: r.count })),
    metrics: ctx.topology.metrics ?? [],
    queries: ctx.topology.queries ?? [],
    totals: { entities: ctx.S.entities.length, relationships: ctx.S.relationships.length, types: v.types.length },
  };
}

type P = Record<string, unknown>;

function plan(ctx: Ctx, op: string, p: P) {
  const s = sch(ctx);
  const need = (...ns: string[]) => {
    for (const n of ns) if (p[n] == null || p[n] === "") ctx.fail(400, { error: `\`${n}\` is required`, code: "invalid" });
  };
  const type = (k: unknown) => s.types.find((t) => t.key === k);
  const rel = (k: unknown) => s.rels.find((r) => r.key === k);
  const ents = (k: unknown) => ctx.S.entities.filter((e) => e.type === k);
  const props = (k: unknown) => ctx.S.proposals.filter((x) => x.change.entity_type === k || x.change.from_type === k || x.change.to_type === k);
  const impactFor = (k: unknown) => {
    const es = ents(k);
    const ids = new Set(es.map((e) => e.id));
    const edges = ctx.S.relationships.filter((r) => ids.has(r.from) || ids.has(r.to));
    const pr = props(k);
    return {
      entities: es.length,
      edges: edges.length,
      properties: 0,
      proposals: pr.length,
      proposals_pending: pr.filter((x) => x.status === "pending").length,
      evidence: pr.reduce((n, x) => n + (x.evidence?.length ?? 0), 0),
      samples: es.slice(0, 5).map((e) => e.name),
      relationship_types: [...new Set(s.rels.filter((r) => r.from === k || r.to === k).map((r) => r.key))],
    };
  };
  const empty: { entities: number; edges: number; properties: number; proposals: number; proposals_pending: number; evidence: number; samples: string[]; relationship_types?: string[] } = { entities: 0, edges: 0, properties: 0, proposals: 0, proposals_pending: 0, evidence: 0, samples: [] };
  const warnings: string[] = [];
  let changes: string[] = [];
  let impact = empty;
  let run: () => { summary: string; kind: string; inverse: Hist["inverse"] } = () => ({ summary: "", kind: "", inverse: null });

  switch (op) {
    case "add_type": {
      const key = String(p.type ?? p.key ?? "");
      need("type");
      if (type(key)) ctx.fail(400, { error: `type ${JSON.stringify(key)} already exists`, code: "exists" });
      changes = [`added type '${key}'`];
      run = () => {
        s.types.push({ key, label: String(p.label ?? key.charAt(0).toUpperCase() + key.slice(1)), description: (p.description as string) ?? null, retired: false, resolution_keys: ["name"], properties: [{ name: "name", type: "STRING" }] });
        return { summary: `added type '${key}'`, kind: "type_added", inverse: { op: "retire_type", params: { type: key } } };
      };
      break;
    }
    case "add_property": {
      need("type", "property");
      const t = type(p.type);
      if (!t) ctx.fail(400, { error: `no such type ${JSON.stringify(p.type)}`, code: "not_found" });
      if (t.properties.some((x) => x.name === p.property)) ctx.fail(400, { error: `${p.type}.${p.property} already exists`, code: "exists" });
      changes = [`added property '${p.type}.${p.property}'`];
      run = () => {
        t.properties.push({ name: String(p.property), type: String(p.property_type ?? "STRING") });
        return { summary: changes[0], kind: "property_added", inverse: null };
      };
      break;
    }
    case "add_relationship": {
      const key = String(p.key ?? p.rel ?? "");
      need("from", "to");
      if (!key) ctx.fail(400, { error: "`key` is required", code: "invalid" });
      changes = [`added relationship '${key}' (${p.from} → ${p.to})`];
      run = () => {
        s.rels.push({ key, from: String(p.from), to: String(p.to), rel_type: key.toUpperCase(), description: (p.description as string) ?? null, properties: [] });
        return { summary: changes[0], kind: "relationship_added", inverse: null };
      };
      break;
    }
    case "rename_type": {
      need("from", "to");
      const t = type(p.from);
      if (!t) ctx.fail(400, { error: `no such type ${JSON.stringify(p.from)}`, code: "not_found" });
      if (type(p.to)) ctx.fail(400, { error: `type ${JSON.stringify(p.to)} already exists`, code: "exists" });
      impact = impactFor(p.from);
      changes = [`renamed type '${p.from}' -> '${p.to}'`];
      if (impact.relationship_types?.length) warnings.push(`relationships re-pointed to the new name: ${impact.relationship_types.join(", ")}`);
      run = () => {
        const from = String(p.from);
        const to = String(p.to);
        t.key = to;
        t.label = String(p.label ?? to.charAt(0).toUpperCase() + to.slice(1).replace(/_/g, " "));
        for (const r of s.rels) {
          if (r.from === from) r.from = to;
          if (r.to === from) r.to = to;
        }
        for (const e of ctx.S.entities) if (e.type === from) e.type = to;
        for (const x of ctx.S.proposals) {
          if (x.change.entity_type === from) x.change.entity_type = to;
          if (x.change.from_type === from) x.change.from_type = to;
          if (x.change.to_type === from) x.change.to_type = to;
        }
        return { summary: changes[0], kind: "type_renamed", inverse: { op: "rename_type", params: { from: to, to: from } } };
      };
      break;
    }
    case "rename_property": {
      need("type", "from", "to");
      const t = type(p.type);
      const prop = t?.properties.find((x) => x.name === p.from);
      if (!t || !prop) ctx.fail(400, { error: `no such property ${p.type}.${p.from}`, code: "not_found" });
      if (t.resolution_keys.includes(String(p.from))) warnings.push("this property is part of the type's identity; entity ids are kept by lineage");
      const es = ents(p.type).filter((e) => e.props[String(p.from)] != null);
      impact = { ...empty, entities: es.length, properties: es.length, samples: es.slice(0, 5).map((e) => `${e.name}: ${String(e.props[String(p.from)])}`) };
      changes = [`renamed property '${p.type}.${p.from}' -> '${p.to}'`];
      run = () => {
        prop.name = String(p.to);
        if (t.resolution_keys.includes(String(p.from))) t.resolution_keys = t.resolution_keys.map((k) => (k === p.from ? String(p.to) : k));
        for (const e of es) {
          e.props[String(p.to)] = e.props[String(p.from)];
          delete e.props[String(p.from)];
        }
        return { summary: changes[0], kind: "property_renamed", inverse: { op: "rename_property", params: { type: p.type, from: p.to, to: p.from } } };
      };
      break;
    }
    case "rename_relationship": {
      need("from", "to");
      const r = rel(p.from);
      if (!r) ctx.fail(400, { error: `no such relationship ${JSON.stringify(p.from)}`, code: "not_found" });
      const edges = ctx.S.relationships.filter((x) => x.rel === p.from);
      impact = { ...empty, edges: edges.length, samples: edges.slice(0, 5).map((x) => `${ctx.S.entities.find((e) => e.id === x.from)?.name ?? "?"} → ${ctx.S.entities.find((e) => e.id === x.to)?.name ?? "?"}`) };
      changes = [`renamed relationship '${p.from}' -> '${p.to}'`];
      run = () => {
        r.key = String(p.to);
        r.rel_type = String(p.to).toUpperCase();
        for (const x of edges) x.rel = String(p.to);
        return { summary: changes[0], kind: "relationship_renamed", inverse: { op: "rename_relationship", params: { from: p.to, to: p.from } } };
      };
      break;
    }
    case "retire_type":
    case "restore_type": {
      need("type");
      const t = type(p.type);
      if (!t) ctx.fail(400, { error: `no such type ${JSON.stringify(p.type)}`, code: "not_found" });
      if (t.retired === (op === "retire_type")) ctx.fail(400, { error: `${p.type} is already ${op === "retire_type" ? "retired" : "active"}`, code: "no_change" });
      impact = impactFor(p.type);
      changes = [`${op === "retire_type" ? "retired" : "restored"} type '${p.type}'`];
      if (op === "retire_type" && impact.entities) warnings.push(`${impact.entities} entities leave search and the graph but stay in the log — restoring brings them back unchanged`);
      if (op === "retire_type" && impact.proposals_pending) warnings.push(`${impact.proposals_pending} pending proposals of this type can no longer be accepted`);
      run = () => {
        t.retired = op === "retire_type";
        return { summary: changes[0], kind: op === "retire_type" ? "type_retired" : "type_restored", inverse: { op: op === "retire_type" ? "restore_type" : "retire_type", params: { type: p.type } } };
      };
      break;
    }
    case "retype_property": {
      need("type", "property", "to_type");
      const t = type(p.type);
      const prop = t?.properties.find((x) => x.name === p.property);
      if (!t || !prop) ctx.fail(400, { error: `no such property ${p.type}.${p.property}`, code: "not_found" });
      if (t.resolution_keys.includes(String(p.property))) ctx.fail(400, { error: `${p.type}.${p.property} is a resolution key — retyping identity would move entity ids`, code: "identity" });
      const es = ents(p.type).filter((e) => e.props[String(p.property)] != null);
      const bad = p.to_type === "STRING" ? [] : es.filter((e) => Number.isNaN(Number(String(e.props[String(p.property)]).replace(/[$,%]/g, ""))));
      impact = { ...empty, entities: es.length, properties: es.length, samples: es.slice(0, 5).map((e) => `${e.name}: ${String(e.props[String(p.property)])}`) };
      changes = [`retyped '${p.type}.${p.property}' ${prop.type} -> ${p.to_type}`];
      if (bad.length) warnings.push(`${bad.length} value${bad.length === 1 ? "" : "s"} will not convert to ${p.to_type} and stay as text (e.g. ${String(bad[0].props[String(p.property)])})`);
      run = () => {
        const prev = prop.type;
        prop.type = String(p.to_type);
        return { summary: changes[0], kind: "property_retyped", inverse: { op: "retype_property", params: { type: p.type, property: p.property, to_type: prev } } };
      };
      break;
    }
    case "retarget_relationship": {
      need("key");
      const r = rel(p.key);
      if (!r) ctx.fail(400, { error: `no such relationship ${JSON.stringify(p.key)}`, code: "not_found" });
      const edges = ctx.S.relationships.filter((x) => x.rel === p.key);
      const nf = String(p.from_type ?? r.from);
      const nt = String(p.to_type ?? r.to);
      const off = edges.filter((x) => ctx.S.entities.find((e) => e.id === x.from)?.type !== nf || ctx.S.entities.find((e) => e.id === x.to)?.type !== nt);
      impact = { ...empty, edges: edges.length, samples: off.slice(0, 5).map((x) => `${ctx.S.entities.find((e) => e.id === x.from)?.name ?? "?"} → ${ctx.S.entities.find((e) => e.id === x.to)?.name ?? "?"}`) };
      changes = [`retargeted '${p.key}' (${r.from} → ${r.to}) to (${nf} → ${nt})`];
      if (off.length) warnings.push(`${off.length} existing edge${off.length === 1 ? " no longer fits" : "s no longer fit"} the new endpoint types; they are kept and flagged`);
      run = () => {
        const prev = { from_type: r.from, to_type: r.to };
        r.from = nf;
        r.to = nt;
        return { summary: changes[0], kind: "relationship_retargeted", inverse: { op: "retarget_relationship", params: { key: p.key, ...prev } } };
      };
      break;
    }
    case "describe": {
      if (!p.type && !p.rel) ctx.fail(400, { error: "`type` or `rel` is required", code: "invalid" });
      const target = p.type ? type(p.type) : rel(p.rel);
      if (!target) ctx.fail(400, { error: "no such type or relationship", code: "not_found" });
      changes = [`described '${p.type ?? p.rel}'`];
      run = () => {
        const prev = target.description;
        target.description = String(p.description ?? "");
        return { summary: changes[0], kind: p.type ? "type_described" : "relationship_described", inverse: { op: "describe", params: { ...(p.type ? { type: p.type } : { rel: p.rel }), description: prev ?? "" } } };
      };
      break;
    }
    default:
      ctx.fail(400, { error: `unknown op ${JSON.stringify(op)}`, code: "invalid" });
  }
  return { changes, impact, warnings, run };
}

export function schemaPreview(ctx: Ctx, body: P) {
  const { op, preview_fingerprint: _f, ...params } = body;
  const pl = plan(ctx, String(op), params);
  return { op, params, dry_run: true, changes: pl.changes, impact: pl.impact, warnings: pl.warnings, preview_fingerprint: hash(`${op}|${JSON.stringify(params)}|${H.head}`) };
}

export function schemaApply(ctx: Ctx, body: P, undoes: number | null = null) {
  const { op, preview_fingerprint: fp, ...params } = body;
  if (undoes === null && fp !== hash(`${op}|${JSON.stringify(params)}|${H.head}`)) {
    ctx.fail(409, { error: "the project changed since this preview was computed — preview again and confirm the new counts", code: "stale_preview" });
  }
  const pl = plan(ctx, String(op), params);
  const done = pl.run();
  bump(done.kind);
  sch(ctx).history.unshift({ change_id: H.head, kind: done.kind, at: new Date().toISOString(), actor: "you", reason: null, undoes, applied: true, skipped_reason: null, summary: done.summary, inverse: done.inverse });
  return { applied: true, op, params, change_ids: [H.head], impact: pl.impact, warnings: pl.warnings, fingerprint: hash(String(H.head)), ...(undoes ? { undoes } : {}) };
}

export function schemaUndo(ctx: Ctx, changeId: number) {
  const h = sch(ctx).history.find((x) => x.change_id === changeId);
  if (!h) ctx.fail(404, { error: `no schema change ${changeId}`, code: "not_found" });
  if (!h.inverse) ctx.fail(400, { error: "this change cannot be undone", code: "irreversible" });
  if (sch(ctx).history.some((x) => x.undoes === changeId)) ctx.fail(400, { error: "already undone", code: "no_change" });
  return schemaApply(ctx, { op: h.inverse.op, ...h.inverse.params }, changeId);
}

// ---- the conductor ---------------------------------------------------------------------------------

export const CJOBS: { job_id: string; kind: string; mode: string; state: string; progress: { done: number; total: number; stage: string }; proposals: number; error: string | null; started_at: number; finished_at: number | null }[] = [];

export function conductorSchema(ctx: Ctx, mode: string) {
  if (!ctx.llmReady()) ctx.fail(409, { error: "the local model is off — start it in Settings → AI", reason: "local_model_off" });
  if (CJOBS.some((j) => j.state === "running" || j.state === "queued")) ctx.fail(409, { error: "a conductor job is already running", reason: "busy" });
  const job = { job_id: `cj-${Date.now().toString(36)}`, kind: mode === "refine" ? "schema_refine" : "schema_design", mode, state: "running", progress: { done: 0, total: ctx.S.docs.length, stage: "reading documents" }, proposals: 0, error: null, started_at: Date.now() / 1000, finished_at: null as number | null };
  CJOBS.unshift(job);
  const t = setInterval(() => {
    job.progress.done = Math.min(job.progress.total, job.progress.done + Math.ceil(job.progress.total / 8));
    if (job.progress.done >= job.progress.total * 0.75) job.progress.stage = "proposing changes";
    if (job.progress.done >= job.progress.total) {
      clearInterval(t);
      const mk = (op: string, params: P, rationale: string, impact: Partial<ReturnType<typeof schemaPreview>["impact"]>, changes: string[]) => {
        const id = `prop:conductor:${op}:${Math.random().toString(16).slice(2, 10)}`;
        ctx.S.proposals.unshift({
          proposal_id: id,
          origin: "model",
          status: "pending",
          change: { kind: "schema_change", op, params, preview: { impact: { entities: 0, edges: 0, properties: 0, proposals: 0, proposals_pending: 0, evidence: 0, samples: [], ...impact }, warnings: [], changes } },
          evidence: [],
          rationale,
          actor: "assistant",
          basis: "model_proposed",
          model_id: "qwen3.5-4b-q4km",
        } as Proposal);
        bump("proposal_created", { proposal: id });
      };
      mk("add_type", { type: "workstream", description: "A named stream of diligence work with an owner and a due date." }, "Nine passages describe named workstreams with owners (Tech DD, Commercial DD) that no current type can hold.", {}, ["added type 'workstream'"]);
      mk("add_property", { type: "risk", property: "owner" }, "Most risk passages name who owns remediation; today that lives only in free text.", { entities: 16 }, ["added property 'risk.owner'"]);
      mk("describe", { type: "deal", description: "A transaction, contract or financing event — including customer renewals." }, "Renewals are being filed as deals; the description should say so.", {}, ["described 'deal'"]);
      job.proposals = 3;
      (job as Record<string, unknown>).report = { mode, proposed: 3, coverage: { chunks_sampled: 14, chunks_total: 142, documents_sampled: 9, documents_total: 12, documents_missed: [] }, model_id: "qwen3.5-4b-q4km", latency_ms: 4800 };
      job.state = "done";
      job.progress.stage = "done";
      job.finished_at = Date.now() / 1000;
    }
  }, 600);
  return job;
}

// ---- memory admin + embeddings migration ----------------------------------------------------------

export const MIG: { state: string; target?: string; done?: number; total?: number | null; started_at?: number; finished_at?: number | null; error?: string | null; profile?: string; to?: string } = { state: "idle" };
export const EMB = { upgraded: false };

export function migrateStart(ctx: Ctx, target?: string) {
  if (MIG.state === "running") return { ...MIG, error: "a migration is already running" };
  const total = ctx.S.docs.reduce((n, d) => n + d.chunks.length, 0);
  Object.assign(MIG, { state: "running", target: target ?? "onnx:bge-small-en-v1.5", done: 0, total: null, started_at: Date.now() / 1000, finished_at: null, error: null });
  setTimeout(() => (MIG.total = total), 300);
  const t = setInterval(() => {
    MIG.done = Math.min(total, (MIG.done ?? 0) + Math.ceil(total / 12));
    if ((MIG.done ?? 0) >= total) {
      clearInterval(t);
      Object.assign(MIG, { state: "done", finished_at: Date.now() / 1000, profile: ctx.S.active, to: "onnx/BAAI/bge-small-en-v1.5 dim 384" });
      EMB.upgraded = true;
    }
  }, 280);
  return { ...MIG };
}
