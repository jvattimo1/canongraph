// cg26 mock: the memory's subject (GET/POST /v1/subject, /undo, /links/remove) and the weak links
// it draws in /viewdata. Dev-only affordances:
//   ?subject=confirmed   start with the subject confirmed (dashed links visible at once)
//   ?subject=none        nothing inferred yet
//   ?subject=admin       confirming answers 403 (the app token lacks the admin role)

type Fail = (status: number, body: Record<string, unknown>) => never;

export interface SubjectCtx {
  S: { entities: { id: string; type: string; name: string }[]; relationships: { from: string; to: string }[]; docs: { doc_id: string }[] };
  fail: Fail;
}

const params = typeof location !== "undefined" ? new URLSearchParams(location.search) : new URLSearchParams();
const mode = params.get("subject");

const SUBJECT = { entity_id: "e_org_6d3f0c1bd6", name: "Northwind Mobility" };

/** entities the fixture's documents mention with no stated relationship — the weak-link candidates */
export const ISOLATED = [
  { id: "e_tec_iso_helm", type: "technology", name: "Helm charts", props: {} },
  { id: "e_tec_iso_iso27001", type: "technology", name: "ISO 27001", props: {} },
  { id: "e_loc_iso_rotterdam", type: "location", name: "Rotterdam", props: {} },
  { id: "e_met_iso_churn", type: "metric", name: "Churn clause exposure", props: {} },
  { id: "e_rsk_iso_keyperson", type: "risk", name: "Key-person dependency", props: {} },
  { id: "e_per_iso_rhodes", type: "person", name: "Elliot Rhodes", props: {} },
];

const CANDIDATES = [
  { form: "Northwind Mobility, Inc.", kind: "descriptor", suggested: true, why: "The full legal name on the CIM cover and in the board deck", documents: 4 },
  { form: "Northwind", kind: "descriptor", suggested: true, why: "Used alone in 9 documents where no other Northwind is named", documents: 9 },
  { form: "NWM", kind: "acronym", suggested: true, why: "Initials of Northwind Mobility; defined as “(NWM)” in the management presentation", documents: 3 },
  { form: "Project Beacon", kind: "title_only", suggested: false, why: "Found in 5 document titles, never in the body text", documents: 5 },
] as const;

const ALTERNATIVES = [
  { entity_id: "e_org_e4d5fbe1f5", name: "Parkline Systems", score: 0.41, titled_documents: 1, mentioned_documents: 7 },
  { entity_id: "e_org_e362694388", name: "Halvard Capital", score: 0.33, titled_documents: 0, mentioned_documents: 6 },
  { entity_id: "e_org_18bb1a5677", name: "CurbCo", score: 0.18, titled_documents: 0, mentioned_documents: 4 },
];

const M = {
  state: (mode === "confirmed" ? "confirmed" : mode === "none" ? "none" : "inferred") as "none" | "inferred" | "confirmed",
  subject: { ...SUBJECT },
  forms: mode === "confirmed" ? ["Northwind Mobility, Inc.", "Northwind", "NWM"] : ([] as string[]),
  removed: new Set<string>(),
  /** links appear a moment after confirming — the engine adds them in the background */
  linksReadyAt: 0,
  confirmedAt: mode === "confirmed" ? new Date(Date.now() - 3 * 86400000).toISOString() : null as string | null,
};

function isolatedIds(ctx: SubjectCtx): string[] {
  const deg = new Set<string>();
  for (const r of ctx.S.relationships) {
    deg.add(r.from);
    deg.add(r.to);
  }
  return ctx.S.entities.filter((e) => e.type !== "document" && e.id !== M.subject.entity_id && !deg.has(e.id)).map((e) => e.id);
}

/** the weak edges /viewdata draws right now (none until confirmed and the refresh has landed) */
export function weakEdges(ctx: SubjectCtx, ids: Set<string>) {
  if (M.state !== "confirmed" || Date.now() < M.linksReadyAt || !ids.has(M.subject.entity_id)) return [];
  return isolatedIds(ctx)
    .filter((id) => ids.has(id) && !M.removed.has(id))
    .map((id, i) => ({ from: id, to: M.subject.entity_id, rel: "appears_with_subject", kind: "weak", documents: 1 + ((i * 3) % 5), passages: 2 + ((i * 5) % 7) }));
}

export function drawnSubject() {
  return M.state === "confirmed" ? { entity_id: M.subject.entity_id, name: M.subject.name, confirmed: true as const } : null;
}

function view(ctx: SubjectCtx) {
  const documents = ctx.S.docs.length;
  if (!documents || M.state === "none") {
    return { state: "none", reason: documents ? "no organization stands out across the documents yet" : "no documents to read yet", forms: [], candidates: [], alternatives: [], weak_links: 0, documents };
  }
  const confirmed = new Set(M.forms.map((f) => f.toLowerCase()));
  const isDefault = M.subject.entity_id === SUBJECT.entity_id;
  const candidates = [
    ...(isDefault ? CANDIDATES.map((c) => ({ ...c, confirmed: M.state === "confirmed" && confirmed.has(c.form.toLowerCase()) })) : []),
    ...M.forms.filter((f) => !CANDIDATES.some((c) => c.form.toLowerCase() === f.toLowerCase()) || !isDefault).map((f) => ({ form: f, kind: "added", suggested: false, confirmed: true, why: "Added by a person" })),
  ];
  const weak = weakEdges(ctx, new Set(ctx.S.entities.map((e) => e.id))).length;
  return {
    state: M.state,
    subject: { ...M.subject },
    forms: M.state === "confirmed" ? [...M.forms] : [],
    candidates,
    alternatives: ALTERNATIVES.filter((a) => a.entity_id !== M.subject.entity_id).concat(isDefault ? [] : [{ entity_id: SUBJECT.entity_id, name: SUBJECT.name, score: 0.72, titled_documents: 6, mentioned_documents: 14 }]),
    weak_links: weak,
    documents,
    ...(M.state === "confirmed" ? { confirmed_by: "you", confirmed_at: M.confirmedAt ?? new Date().toISOString() } : {}),
  };
}

export function route(ctx: SubjectCtx, p: string, body: Record<string, unknown> | undefined): unknown {
  if (p === "/api/v1/subject" && !body) return view(ctx);
  if (p === "/api/v1/subject") {
    if (mode === "admin") ctx.fail(403, { error: "confirming the subject needs the admin role on this project" });
    const name = String(body!.subject ?? "").trim();
    const org = ctx.S.entities.find((e) => e.type === "organization" && (e.id === name || e.name.toLowerCase() === name.toLowerCase()));
    if (!org) ctx.fail(400, { error: `'${name}' is not an organization in this project — pick one of the suggestions, or check the spelling`, reason: "not_an_organization" });
    const forms = [...new Set(((body!.forms as unknown[]) ?? []).map((f) => String(f).trim()).filter(Boolean))];
    const skipped = forms.filter((f) => ctx.S.entities.some((e) => e.type === "organization" && e.id !== org!.id && e.name.toLowerCase() === f.toLowerCase())).map((f) => ({ form: f, reason: "another organization already has this name" }));
    const kept = forms.filter((f) => !skipped.some((s) => s.form === f));
    M.state = "confirmed";
    M.subject = { entity_id: org!.id, name: org!.name };
    M.forms = kept;
    M.removed.clear();
    M.linksReadyAt = Date.now() + 1500;
    M.confirmedAt = new Date().toISOString();
    return { subject: org!.name, entity_id: org!.id, forms: kept, merged: [], aliased: kept, skipped, refresh: { status: "running" } };
  }
  if (p === "/api/v1/subject/undo") {
    if (M.state !== "confirmed") return { undone: false, reason: "no subject has been confirmed in this project" };
    const was = M.subject.name;
    M.state = "inferred";
    M.subject = { ...SUBJECT };
    M.forms = [];
    M.removed.clear();
    return { undone: true, subject: was };
  }
  if (p === "/api/v1/subject/links/remove") {
    const live = weakEdges(ctx, new Set(ctx.S.entities.map((e) => e.id)));
    if (body?.all) {
      for (const e of live) M.removed.add(e.from);
      return { removed: live.length };
    }
    const id = String(body?.entity_id ?? "");
    const hit = live.some((e) => e.from === id);
    if (hit) M.removed.add(id);
    return { removed: hit ? 1 : 0 };
  }
  return ctx.fail(404, { error: "Not Found" });
}
