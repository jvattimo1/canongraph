// Mock of canongraph/conflicts (CG 2.3): a few findings over the fixture memory, in the engine's
// exact shapes, with resolutions that record, count toward reliability and undo.
import { isNewerSource, keptOlder, type Conflict, type ConflictListing, type ConflictQuestion, type Disputed, type Issue, type IssueListing, type IssueSource, type IssueValue } from "../lib/conflicts";

const rel = { reliability: 0.5, confirmed: 0, contradicted: 0, weight: 1 };
const side = (claim: string, value: string, quote: string, doc: string, date: string | null, trust: string | null, chunk?: string) => ({
  claim_id: claim, value, quote, doc_id: doc, document: doc, document_date: date, chunk_id: chunk ?? `chunk:docver:${doc}:v1:000000:mock`,
  char_start: 0, char_end: quote.length, source_kind: "fact", trust, scope: {}, reliability: { ...rel },
});

const BASE: Conflict[] = [
  {
    // cg31: a third statement of the same role, from a document with a very long file name — the
    // question card must keep it inside the card (ellipsized, full name on hover)
    id: "cf:mock-dana-role-long", detector: "property", entity_id: "e_per_7f66e6f648", entity: "Dana Whitfield", aspect: "role", verdict: "conflict",
    reason: "'Chief Financial Officer' vs 'Interim Chief Financial and Operating Officer'", materiality: 0.71, status: "open",
    sides: [
      side("cl:1", "Chief Financial Officer", "The data room was updated on the morning of the session. Dana Whitfield serves as Chief Financial Officer at Northwind Mobility.", "Customer call — Aldermoor.md", "2026-09", "auto", "chunk:docver:Customer call — Aldermoor.md:v1:000000:15441b118465"),
      side("cl:9", "Interim Chief Financial and Operating Officer", "Northwind Mobility appointed Dana Whitfield as Interim Chief Financial and Operating Officer pending the completion of the carve-out, with responsibility for treasury, procurement, the integration management office and the transitional services agreement with the former parent.", "Project Kestrel — Confirmatory Financial, Tax and Operational Due Diligence Report — FINAL DRAFT v7 (clean, for distribution to the investment committee).pdf", "2025-11", null),
    ],
  },
  {
    id: "cf:mock-dana-role", detector: "property", entity_id: "e_per_7f66e6f648", entity: "Dana Whitfield", aspect: "role", verdict: "conflict",
    reason: "'Chief Financial Officer' vs 'Chief Operating Officer'", materiality: 0.82, status: "open",
    sides: [
      side("cl:1", "Chief Financial Officer", "The data room was updated on the morning of the session. Dana Whitfield serves as Chief Financial Officer at Northwind Mobility.", "Customer call — Aldermoor.md", "2026-09", "auto", "chunk:docver:Customer call — Aldermoor.md:v1:000000:15441b118465"),
      side("cl:2", "Chief Operating Officer", "Dana Whitfield, who moved into the Chief Operating Officer role in August, will own the integration.", "Customer call — Brightwater.md", "2026-09", "tentative", "chunk:docver:Customer call — Brightwater.md:v1:000000:2ad4f1e733aa"),
    ],
    advice: { verdict: "second is newer", note: "The Brightwater call describes a move in August; the Aldermoor call may predate it.", model: "qwen3.5-4b" },
  },
  {
    id: "cf:mock-nw-founded", detector: "property", entity_id: "e_org_6d3f0c1bd6", entity: "Northwind Mobility", aspect: "founded", verdict: "conflict",
    reason: "2014 vs 2013 for the same event", materiality: 0.64, status: "open",
    sides: [
      side("cl:3", "2014", "Northwind Mobility was founded in 2014 in Chicago and now operates in 31 cities.", "Northwind CIM 2026.pdf", "2026-03", "confirmed", "chunk:docver:Northwind CIM 2026.pdf:v1:000000:20609a2a083b"),
      side("cl:4", "2013", "Founded 2013 · HQ Chicago · 410 employees", "Management presentation.pptx", "2026-05", "auto", "chunk:docver:Management presentation.pptx:v1:000000:795e7683447f"),
    ],
  },
  {
    id: "cf:mock-nw-arr", detector: "property", entity_id: "e_org_6d3f0c1bd6", entity: "Northwind Mobility", aspect: "arr", verdict: "change_over_time", order: "a_then_b",
    reason: "dated and ordered — a change over time", materiality: 0.58, status: "open",
    sides: [
      side("cl:5", "$41.0M", "ARR reached $41.0M at the end of Q1 2026.", "Q2 board deck.pdf", "2026-Q1", "auto"),
      side("cl:6", "$44.2M", "ARR was $44.2M at the end of June 2026.", "Northwind CIM 2026.pdf", "2026-06", "auto"),
    ],
  },
  {
    // 2.6: two documents dated years apart disagree; the newer one's value is current
    id: "cf:mock-nw-staff-newer", detector: "property", entity_id: "e_org_6d3f0c1bd6", entity: "Northwind Mobility", aspect: "headcount", verdict: "change_over_time", order: "a_then_b",
    basis: "newer_source", current: 1,
    reason: "the newer source (30 Jun 2026) supersedes the older one (Feb 2021) — the older value is kept as history", materiality: 0.46, status: "open",
    sides: [
      { ...side("cl:9", "410", "The engineering organisation numbers 410 across three sites.", "Tech DD findings.docx", "2021-02", "auto"), document_date_display: "Feb 2021" },
      { ...side("cl:10", "620", "Headcount stands at 620 as at 30 June 2026.", "Management presentation.pptx", "2026-06-30", "auto"), document_date_display: "30 Jun 2026" },
    ],
    // 2.7: the update, as the engine states it
    update: {
      from: { value: "410", date: "Feb 2021", doc_id: "Tech DD findings.docx", document: "Tech DD findings.docx" },
      to: { value: "620", date: "30 Jun 2026", doc_id: "Management presentation.pptx", document: "Management presentation.pptx" },
      sentence: "updated from 410 (Feb 2021) to 620 (30 Jun 2026)",
    },
  },
  {
    // 2.7: the newer-source rule at a SHORT gap — the two documents' date intervals do not overlap
    id: "cf:mock-nw-cities-newer", detector: "property", entity_id: "e_org_6d3f0c1bd6", entity: "Northwind Mobility", aspect: "cities", verdict: "change_over_time", order: "a_then_b",
    basis: "newer_source", current: 1,
    reason: "the newer source (May 2026) supersedes the older one (Mar 2026) — the older value is kept as history", materiality: 0.31, status: "open",
    sides: [
      { ...side("cl:11", "31", "Northwind Mobility was founded in 2014 in Chicago and now operates in 31 cities.", "Northwind CIM 2026.pdf", "2026-03", "auto"), document_date_display: "Mar 2026" },
      { ...side("cl:12", "34", "Live in 34 cities across North America.", "Management presentation.pptx", "2026-05", "auto"), document_date_display: "May 2026" },
    ],
    update: {
      from: { value: "31", date: "Mar 2026", doc_id: "Northwind CIM 2026.pdf", document: "Northwind CIM 2026.pdf" },
      to: { value: "34", date: "May 2026", doc_id: "Management presentation.pptx", document: "Management presentation.pptx" },
      sentence: "updated from 31 (Mar 2026) to 34 (May 2026)",
    },
  },
  {
    id: "cf:mock-nw-headcount", detector: "property", entity_id: "e_org_6d3f0c1bd6", entity: "Northwind Mobility", aspect: "employees", verdict: "rounding",
    reason: "~400 and 410 at different precision", materiality: 0.2, status: "open",
    sides: [
      side("cl:7", "~400", "a team of roughly 400 people", "Tech DD findings.docx", null, "auto"),
      side("cl:8", "410", "Founded 2013 · HQ Chicago · 410 employees", "Management presentation.pptx", "2026-05", "auto"),
    ],
  },
  {
    // Graph 2.0 K1: a disagreement resolved by SOURCE AUTHORITY — management accounts outrank the
    // deck, 1.5 % apart: the accounts' value stands, the deck's is kept (Auto-resolved, Send to me)
    id: "cf:mock-nw-revenue-authority", detector: "property", entity_id: "e_org_6d3f0c1bd6", entity: "Northwind Mobility", aspect: "revenue", verdict: "conflict",
    reason: "$38.4M vs $39.0M — the same measure, scope and period", materiality: 0.4, status: "auto", current: 0,
    klass: "authority", auto: true, klass_code: "authority",
    klass_reason: "management accounts outrank deck / marketing in this project's source authority — Northwind management accounts FY26.xlsx is current, Management presentation.pptx kept",
    sides: [
      { ...side("cl:13", "$38.4M", "Revenue FY26: $38.4M", "Northwind management accounts FY26.xlsx", "2026-04", "auto"), period: "FY26", as_of: "Apr 2026", authority: "management_accounts", authority_label: "Management accounts" },
      { ...side("cl:14", "$39.0M", "FY26 revenue of $39.0M", "Management presentation.pptx", "2026-05", "auto"), period: "FY26", as_of: "May 2026", authority: "deck", authority_label: "Deck / marketing" },
    ],
  },
];

const S = { conflicts: JSON.parse(JSON.stringify(BASE)) as Conflict[], log: [] as { id: string; resolution: string; pick?: number; outdated?: number }[] };

function reliabilityOf(doc: string | null | undefined) {
  let g = 0;
  let b = 0;
  for (const r of S.log) {
    const c = S.conflicts.find((x) => x.id === r.id);
    if (!c) continue;
    if (r.resolution === "pick" && r.pick != null) {
      if (c.sides[r.pick].doc_id === doc) g++;
      if (c.sides[1 - r.pick].doc_id === doc) b++;
    }
    if (r.resolution === "source_outdated" && r.outdated != null && c.sides[r.outdated].doc_id === doc) b++;
  }
  const rr = (1 + g) / (2 + g + b);
  return { reliability: Math.round(rr * 1000) / 1000, confirmed: g, contradicted: b, weight: Math.min(1, rr / 0.5) };
}

function decorate(c: Conflict): Conflict {
  const r = S.log.find((x) => x.id === c.id);
  return {
    ...c,
    // K1: a person's resolution wins; `reopen` sends an auto-resolved one back to the person
    status: r ? (r.resolution === "reopen" ? "open" : "resolved") : c.auto ? "auto" : "open",
    ...(r ? { resolution: { resolution: r.resolution as never, pick: r.pick, outdated: r.outdated, actor: "you" } } : {}),
    sides: c.sides.map((s) => ({ ...s, reliability: reliabilityOf(s.doc_id) })) as Conflict["sides"],
  };
}

export function listing(q: URLSearchParams, liveEntities: Set<string>): ConflictListing {
  const status = q.get("status") ?? "open";
  const verdict = q.get("verdict");
  const entity = (q.get("entity") ?? "").toLowerCase();
  const all = S.conflicts.filter((c) => liveEntities.has(c.entity_id)).map(decorate);
  // 2.7: `status=updates` — the newer-source updates a person has not reverted
  const isOpenUpdate = (c: Conflict) => isNewerSource(c) && !keptOlder(c);
  let rows = status === "updates" ? all.filter(isOpenUpdate) : verdict ? all.filter((c) => c.verdict === verdict) : status === "open" ? all.filter((c) => c.verdict === "conflict") : all;
  if (status !== "all" && status !== "updates") rows = rows.filter((c) => c.status === status);
  if (entity) rows = rows.filter((c) => (c.entity ?? "").toLowerCase() === entity || c.entity_id === entity);
  rows.sort((a, b) => b.materiality - a.materiality);
  const groups = new Map<string, { entity_id: string; entity?: string | null; conflicts: Conflict[]; max_materiality: number }>();
  for (const c of rows) {
    const g = groups.get(c.entity_id) ?? { entity_id: c.entity_id, entity: c.entity, conflicts: [], max_materiality: 0 };
    g.conflicts.push(c);
    g.max_materiality = Math.max(g.max_materiality, c.materiality);
    groups.set(c.entity_id, g);
  }
  const by: Record<string, number> = {};
  const byClass: Record<string, number> = {};
  for (const c of all) {
    if (c.status !== "auto") by[c.verdict] = (by[c.verdict] ?? 0) + 1;
    if (c.verdict === "conflict" && c.status !== "resolved") byClass[c.klass ?? "genuine"] = (byClass[c.klass ?? "genuine"] ?? 0) + 1;
  }
  const out: ConflictListing = { groups: [...groups.values()].sort((a, b) => b.max_materiality - a.max_materiality), count: rows.length, total: rows.length, by_verdict: by, updates: all.filter(isOpenUpdate).length, auto: all.filter((c) => c.status === "auto").length, by_class: byClass };
  if (q.get("questions") === "1" && status === "open") {
    out.questions = questions(rows.filter((c) => c.status === "open"));
    out.question_total = out.questions.length;
  }
  return out;
}

/** cg31 — the engine's one-question-per-(entity, measure) view (canongraph/conflicts/questions.py),
 * simplified for the preview: equal values merge, the newest dated source is recommended. */
function questions(rows: Conflict[]): ConflictQuestion[] {
  const by = new Map<string, Conflict[]>();
  for (const c of rows) by.set(`${c.entity_id}|${c.aspect}`, [...(by.get(`${c.entity_id}|${c.aspect}`) ?? []), c]);
  const out: ConflictQuestion[] = [];
  for (const cs of by.values()) {
    const values: ConflictQuestion["values"] = [];
    for (const c of cs)
      for (const s of c.sides) {
        let v = values.find((x) => x.value.toLowerCase() === String(s.value).toLowerCase());
        if (!v) values.push((v = { value: s.value, forms: [s.value], sources: [], documents: 0 }));
        if (!v.sources.some((x) => x.doc_id === s.doc_id))
          v.sources.push({ doc_id: s.doc_id, document: s.document, name: String(s.document ?? s.doc_id).replace(/\.[a-z]+$/, ""), document_date: s.document_date, document_date_display: s.document_date_display, quote: s.quote, trust: s.trust, reliability: 1 });
        v.documents = v.sources.length;
      }
    if (values.length < 2) continue;
    const newest = (v: (typeof values)[number]) => v.sources.map((s) => String(s.document_date ?? "")).sort().pop() ?? "";
    const order = values.map((v, i) => [newest(v), i] as const).sort((a, b) => (a[0] < b[0] ? 1 : -1));
    const rec = order[0][0] && order[0][0] !== order[1]?.[0] ? order[0][1] : null;
    const one = (v: (typeof values)[number]) => `${v.value} (${v.sources[0].name}${v.sources[0].document_date ? ", " + v.sources[0].document_date : ""})`;
    const what = cs[0].aspect.replace(/^prop:|^rel:/, "").replace(/_/g, " ");
    const docs = new Set(values.flatMap((v) => v.sources.map((s) => s.doc_id))).size;
    out.push({
      id: `cq:${cs[0].entity_id}:${cs[0].aspect}`, entity_id: cs[0].entity_id, entity: cs[0].entity, aspect: cs[0].aspect, verdict: cs[0].verdict,
      values, documents: docs, conflict_ids: cs.map((c) => c.id), materiality: Math.max(...cs.map((c) => c.materiality)),
      recommended: rec, recommendation: rec != null ? "the newest source — the value is one that changes over time" : "the sources are dated the same — a person decides",
      sentence: `${docs === 2 && values.length === 2 ? `Two documents give ${cs[0].entity}'s ${what} differently` : `${docs} documents give ${cs[0].entity}'s ${what} ${values.length} different ways`}: ${values.map(one).join(" vs ")}.`,
    });
  }
  return out.sort((a, b) => b.materiality - a.materiality);
}

export function resolveQuestion(body: Record<string, unknown>) {
  const ids = S.conflicts.filter((c) => c.entity_id === body.entity_id && c.aspect === body.aspect).map((c) => c.id);
  if (!ids.length) throw new Error(`400: ${JSON.stringify({ error: "no open finding for that entity and measure" })}`);
  const batch = `cfb:mock${S.log.length}`;
  for (const id of ids) {
    S.log = S.log.filter((r) => r.id !== id);
    S.log.push({ id, resolution: body.resolution === "pick" ? "pick" : String(body.resolution), batch } as never);
  }
  return { batch_id: batch, resolved: ids.length, skipped: 0, conflicts: ids.length };
}

export function undoBatch(body: Record<string, unknown>) {
  if (CHECKS.some((k) => k.batch === body.batch_id)) {
    CHECKS = CHECKS.filter((k) => k.batch !== body.batch_id);
    return { batch_id: body.batch_id, undone: 1 };
  }
  const n = S.log.filter((r) => (r as { batch?: string }).batch === body.batch_id).length;
  S.log = S.log.filter((r) => (r as { batch?: string }).batch !== body.batch_id);
  return { batch_id: body.batch_id, undone: n };
}

export function resolve(body: Record<string, unknown>) {
  const id = String(body.id ?? "");
  const found = S.conflicts.find((c) => c.id === id);
  if (!found) throw new Error(`400: ${JSON.stringify({ error: `no conflict '${id}'` })}`);
  if (body.resolution === "reopen" && !found.auto) throw new Error(`400: ${JSON.stringify({ error: "only a disagreement resolved automatically can be reopened" })}`);
  S.log = S.log.filter((r) => r.id !== id);
  S.log.push({ id, resolution: String(body.resolution), pick: body.pick as number | undefined, outdated: body.outdated as number | undefined });
  return { conflict_id: id, resolution: body.resolution, wrote_fact: body.resolution === "pick" };
}

export function undo(body: Record<string, unknown>) {
  const id = String(body.id ?? "");
  const ck = CHECKS.find((k) => ISSUES.find((i) => i.id === k.id)?.conflict_ids.includes(id));
  if (ck) {
    CHECKS = CHECKS.filter((k) => k !== ck);
    return { conflict_id: id, undone: 1 };
  }
  if (!S.log.some((r) => r.id === id)) throw new Error(`400: ${JSON.stringify({ error: `conflict '${id}' has no resolution to undo` })}`);
  S.log = S.log.filter((r) => r.id !== id);
  return { conflict_id: id, undone: 1 };
}

export function consistency(docId: string) {
  const mine = S.conflicts.map(decorate).filter((c) => c.sides.some((s) => s.doc_id === docId));
  const n = mine.filter((c) => c.verdict === "conflict").length;
  const ch = mine.filter((c) => c.verdict === "change_over_time").length;
  const counts: Record<string, number> = {};
  for (const c of mine) counts[c.verdict] = (counts[c.verdict] ?? 0) + 1;
  return { doc_id: docId, counts, disagrees: n, changes: ch, against_documents: [], summary: `This document disagrees with ${n} thing${n === 1 ? "" : "s"} you already know`, conflicts: mine.filter((c) => c.verdict === "conflict" || c.verdict === "change_over_time") };
}

export function reliability() {
  const docs = new Set(S.conflicts.flatMap((c) => c.sides.map((s) => s.doc_id!)));
  return { documents: [...docs].map((d) => ({ doc_id: d, ...reliabilityOf(d) })), model: "(1 + confirmed) / (2 + confirmed + contradicted)" };
}

/** `disputed` for a passage whose chunk states one side of an open conflict */
export function disputedFor(p: { chunk_id?: string | null; doc_id?: string | null; text?: string }): Disputed[] | undefined {
  const chunkId = p.chunk_id;
  if (!chunkId) return undefined;
  const out: Disputed[] = [];
  for (const c of S.conflicts.map(decorate)) {
    if (c.verdict !== "conflict" || c.status !== "open") continue;
    c.sides.forEach((s, i) => {
      if (s.chunk_id === chunkId || (s.doc_id === p.doc_id && (p.text ?? "").includes(s.value))) {
        const o = c.sides[1 - i];
        out.push({ conflict_id: c.id, entity: c.entity, aspect: c.aspect, this_side: s.value, other_side: { value: o.value, document: o.document, quote: o.quote } });
      }
    });
  }
  return out.length ? out : undefined;
}


// ---- cg83: the call-out list (GET /api/v1/conflicts/issues, POST /conflicts/check) ---------------
// Fictional companies only; the same Issue shape the engine returns. Entity ids are the fixture
// graph's, so a company name opens its node.
const src = (doc: string, quote: string, where: string, date: string, dateDisplay: string, authority: string, rank: number): IssueSource => ({
  doc_id: doc, name: doc.replace(/\.[a-z]+$/i, ""), quote, char_start: 0, char_end: quote.length, chunk_id: `chunk:docver:${doc}:v1:000000:mock`,
  document_date: date, document_date_display: dateDisplay, where, authority, authority_rank: rank,
});
const val = (value: string, display: string, sources: IssueSource[], trust = "auto"): IssueValue => ({ value, display, documents: sources.length, trust, sources });
type Seed = Omit<Issue, "checked">;
const NW = { entity_id: "e_org_6d3f0c1bd6", entity: "Northwind Mobility" };

const ISSUES: Seed[] = [
  {
    id: "iss:nw-revenue", ...NW, aspect: "revenue", measure: "revenue",
    headline: "Northwind Mobility revenue: $41.0M in Audited accounts (p.12) vs $39.5M in Board deck (slide 4) — differs by $1.5M (3.7%)",
    values: [
      val("$41.0M", "$41.0M", [
        src("Audited accounts FY2025.pdf", "Total revenue for the year ended 31 December 2025 was $41.0M, up from $36.2M.", "p.12", "2026-03-18", "18 Mar 2026", "Audited financials", 1),
        src("Lender presentation.pdf", "FY2025 revenue of $41.0M (audited).", "p.6", "2026-04-02", "2 Apr 2026", "Third-party document", 3),
        src("Northwind CIM 2026.pdf", "Revenue reached $41.0M in FY2025.", "p.9", "2026-03-30", "30 Mar 2026", "Company document", 2),
      ], "confirmed"),
      val("$39.5M", "$39.5M", [src("Board deck Q1.pptx", "FY2025 revenue closed at $39.5M, slightly ahead of plan.", "slide 4", "2026-02-10", "10 Feb 2026", "Management deck", 2)]),
    ],
    difference: { abs: 1.5e6, pct: 0.037, abs_display: "$1.5M", pct_display: "3.7%", between: [0, 1] },
    same_in: 3, rank: 0.93, conflict_ids: ["cf:iss-1", "cf:iss-1b"],
  },
  {
    id: "iss:nw-headcount", ...NW, aspect: "headcount", measure: "headcount",
    headline: "Northwind Mobility headcount: three documents give three figures — 620 in Management presentation (slide 7), 585 in Customer call — Aldermoor, 410 in Tech DD findings (p.3)",
    values: [
      val("620", "620", [src("Management presentation.pptx", "Headcount stands at 620 across 31 cities.", "slide 7", "2026-06-30", "30 Jun 2026", "Management deck", 2)]),
      val("585", "585", [src("Customer call — Aldermoor.md", "They told us they are about 585 people now, mostly engineering.", "00:14:20", "2026-09-04", "4 Sep 2026", "Call transcript", 4)]),
      val("410", "410", [src("Tech DD findings.docx", "The engineering organisation numbers 410 across three sites.", "p.3", "2026-02-11", "11 Feb 2026", "Third-party document", 3)]),
    ],
    difference: { abs: 210, pct: 0.339, abs_display: "210", pct_display: "33.9%", between: [0, 2] },
    same_in: 1, rank: 0.71, conflict_ids: ["cf:iss-2"],
  },
  {
    id: "iss:mb-assets", entity_id: "e_org_7cb58c3851", entity: "Meridian Bank", aspect: "total_assets", measure: "total assets",
    headline: "Meridian Bank total assets: $8.4B in Annual report (p.41) vs $8.1B in Investor update (slide 9) — differs by $0.3B (3.6%)",
    values: [
      val("$8.4B", "$8.4B", [src("Meridian annual report 2025.pdf", "Total assets were $8.4B at year end.", "p.41", "2026-02-27", "27 Feb 2026", "Audited financials", 1)], "confirmed"),
      val("$8.1B", "$8.1B", [src("Investor update Q4.pptx", "Balance sheet of $8.1B in total assets.", "slide 9", "2026-01-22", "22 Jan 2026", "Management deck", 2)]),
    ],
    difference: { abs: 3e8, pct: 0.036, abs_display: "$0.3B", pct_display: "3.6%", between: [0, 1] },
    same_in: 1, rank: 0.64, conflict_ids: ["cf:iss-3"],
  },
  {
    id: "iss:qa-margin", entity_id: "e_org_2b0fdd3079", entity: "Quarry Analytics", aspect: "ebitda_margin", measure: "EBITDA margin",
    headline: "Quarry Analytics EBITDA margin: 24% in Model v3 (Summary!B7) vs 19% in Teaser (p.2) — differs by 5 points",
    values: [
      val("24%", "24%", [src("Quarry model v3.xlsx", "EBITDA margin: 24%", "Summary!B7", "2026-05-14", "14 May 2026", "Company model", 2)]),
      val("19%", "19%", [src("Quarry teaser.pdf", "Adjusted EBITDA margin of 19% in the last twelve months.", "p.2", "2026-04-01", "1 Apr 2026", "Marketing document", 4)]),
    ],
    difference: { abs: 0.05, pct: 0.263, abs_display: "5 points", pct_display: "26.3%", between: [0, 1] },
    same_in: 1, rank: 0.52, conflict_ids: ["cf:iss-4"],
  },
  {
    id: "iss:hc-fund", entity_id: "e_org_e362694388", entity: "Halvard Capital", aspect: "fund_size", measure: "fund size",
    headline: "Halvard Capital fund size: $1.20B in Fund III memo (p.3) vs $1.05B in Press note (p.1) — differs by $0.15B (12.5%)",
    values: [
      val("$1.20B", "$1.20B", [src("Fund III memo.pdf", "Fund III closed with $1.20B of commitments.", "p.3", "2026-07-08", "8 Jul 2026", "Company document", 2)]),
      val("$1.05B", "$1.05B", [src("Press note.docx", "Halvard announced a first close of $1.05B.", "p.1", "2026-03-02", "2 Mar 2026", "Press", 4)]),
    ],
    difference: { abs: 1.5e8, pct: 0.125, abs_display: "$0.15B", pct_display: "12.5%", between: [0, 1] },
    same_in: 1, rank: 0.41, conflict_ids: ["cf:iss-5"],
  },
  {
    id: "iss:kp-founded", entity_id: "e_org_47129282d6", entity: "Kestrel Payments", aspect: "founded", measure: "year founded",
    headline: "Kestrel Payments year founded: 2014 in Company profile (p.1) vs 2013 in Registry extract (row 22) — differs by 1 year",
    values: [
      val("2014", "2014", [src("Kestrel company profile.pdf", "Kestrel Payments was founded in 2014.", "p.1", "2026-03-05", "5 Mar 2026", "Company document", 2)]),
      val("2013", "2013", [src("Registry extract.csv", "Incorporation date 2013-11-04", "Sheet!B22", "2026-02-01", "1 Feb 2026", "Registry", 1)]),
    ],
    difference: { abs: 1, pct: 0.0005, abs_display: "1 year", pct_display: "0.05%", between: [0, 1] },
    same_in: 1, rank: 0.18, conflict_ids: ["cf:iss-6"],
  },
  {
    id: "iss:sr-stores", entity_id: "e_org_eff5a70e15", entity: "Sable Retail Group", aspect: "store_count", measure: "store count",
    headline: "Sable Retail Group store count: 214 in Annual report (p.8) vs 208 in Store list (Stores!A210) — differs by 6 (2.8%)",
    values: [
      val("214", "214", [src("Sable annual report.pdf", "The group operated 214 stores at year end.", "p.8", "2026-03-12", "12 Mar 2026", "Audited financials", 1)], "confirmed"),
      val("208", "208", [src("Sable store list.xlsx", "Active stores: 208", "Stores!A210", "2026-01-15", "15 Jan 2026", "Company model", 2)]),
    ],
    difference: { abs: 6, pct: 0.028, abs_display: "6", pct_display: "2.8%", between: [0, 1] },
    same_in: 1, rank: 0.3, conflict_ids: ["cf:iss-7"],
  },
];

let CHECKS: { id: string; answer: string; kept: string | null; note: string | null; batch: string; at: string }[] = [
  { id: "iss:sr-stores", answer: "a", kept: "214", note: "Store list is dated before the Q1 openings.", batch: "cfb:mock-seed", at: "2026-10-30T09:12:00Z" },
];
let CHECK_N = 0;

function decorateIssue(i: Seed): Issue {
  const k = CHECKS.find((c) => c.id === i.id);
  return { ...i, checked: k ? { answer: k.answer as never, kept: k.kept, note: k.note, by: "you", at: k.at, batch_id: k.batch } : null };
}

export function issues(q: URLSearchParams, liveEntities: Set<string>): IssueListing {
  const status = q.get("status") === "checked" ? "checked" : "open";
  const entity = (q.get("entity") ?? "").toLowerCase();
  const limit = Number(q.get("limit") ?? 60);
  const all = ISSUES.filter((i) => liveEntities.has(i.entity_id)).map(decorateIssue);
  const open = all.filter((i) => !i.checked);
  const checked = all.filter((i) => i.checked);
  let rows = (status === "open" ? open : checked).sort((a, b) => b.rank - a.rank);
  if (entity) rows = rows.filter((i) => (i.entity ?? "").toLowerCase() === entity || i.entity_id === entity);
  rows = rows.slice(0, limit);
  const by = new Map<string, { entity_id: string; entity: string | null; top: number; issues: Issue[] }>();
  for (const i of rows) {
    const c = by.get(i.entity_id) ?? { entity_id: i.entity_id, entity: i.entity, top: 0, issues: [] };
    c.issues.push(i);
    c.top = Math.max(c.top, i.rank);
    by.set(i.entity_id, c);
  }
  const explained = S.conflicts.filter((c) => liveEntities.has(c.entity_id)).map(decorate).filter((c) => c.status === "auto").length;
  return {
    status, count: rows.length, shown: rows.length, open: open.length, checked: checked.length, explained,
    headline: open.length === 0 ? "Your documents agree" : `${open.length} disagreement${open.length === 1 ? "" : "s"} worth checking`,
    companies: [...by.values()].sort((a, b) => b.top - a.top), issues: rows,
  };
}

export function check(body: Record<string, unknown>) {
  const entityId = String(body.entity_id ?? "");
  const aspect = String(body.aspect ?? "");
  const found = ISSUES.find((i) => i.entity_id === entityId && i.aspect === aspect);
  if (!found) throw new Error(`400: ${JSON.stringify({ error: "no open disagreement for that entity and measure" })}`);
  const answer = String(body.answer ?? "");
  if (!["a", "b", "both", "neither"].includes(answer)) throw new Error(`400: ${JSON.stringify({ error: "answer must be a, b, both or neither" })}`);
  if ((answer === "a" || answer === "b") && body.keep_value == null) throw new Error(`400: ${JSON.stringify({ error: "keep_value is required for a or b" })}`);
  const batch = `cfb:mock-check-${++CHECK_N}`;
  CHECKS = CHECKS.filter((c) => c.id !== found.id).concat({ id: found.id, answer, kept: body.keep_value != null ? String(body.keep_value) : null, note: body.note != null ? String(body.note) : null, batch, at: new Date().toISOString() });
  return { batch_id: batch, resolved: found.conflict_ids.length };
}

// ---- cg83: "possibly the same as …" ----------------------------------------------------------------
let PAIRS = [
  {
    proposal_id: "p_same_nw", entity_id: "e_org_6d3f0c1bd6", other_id: "e_org_northwind_inc", other: "Northwind Mobility Inc.",
    quote: "Northwind Mobility Inc. completed the carve-out in March and now reports separately.", document: "Project Kestrel — Confirmatory DD Report.pdf", doc_id: "Project Kestrel — Confirmatory DD Report.pdf",
    entity_type: "organization", why: "Same name apart from the legal suffix, same city, and the same chief financial officer.", status: "set_aside" as "set_aside" | "accepted" | "rejected",
  },
];
export function possibleSame(entityId: string | null) {
  const open = PAIRS.filter((p) => p.status === "set_aside");
  const strip = ({ status: _s, ...p }: (typeof PAIRS)[number]) => p;
  if (!entityId) return { count: open.length, pairs: open.map(strip) };
  const notes = open.filter((p) => p.entity_id === entityId || p.other_id === entityId).map(strip);
  return { entity_id: entityId, notes };
}
export function decidePair(proposalId: string, to: "accepted" | "rejected") {
  const p = PAIRS.find((x) => x.proposal_id === proposalId);
  if (!p) return false;
  p.status = to;
  return true;
}

/** cg163: the engine's answer while it has no conflicts base yet (canongraph/conflicts/rest.py
 * `_issues_building`). */
export function issuesBuilding(status: "open" | "checked"): IssueListing {
  return { status, count: 0, shown: 0, open: 0, checked: 0, explained: 0, headline: "Looking for disagreements", companies: [], issues: [], building: true, retry_after: 2 };
}
