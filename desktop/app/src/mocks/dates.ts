// Mock of CG 2.6 document dates (canongraph/docdates): one "as of" date per fixture document, the
// "older — may be out of date" badge (18 months behind the newest document), and a person's
// correction. Fictional throughout — every name here is a fixture name.
import * as PIC from "./picture";
import type { DocDate, DocDateLite, Older } from "../lib/types";

const ABBR = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const BASIS_TEXT: Record<string, string> = {
  metadata_created: "the file's creation date",
  metadata_modified: "the file's last-modified date",
  title: "the title / cover",
  filename: "the file name",
  text: "a date the document states",
  user: "set by you",
};
const ord = (y: number, m: number) => y * 12 + (m - 1);

function mk(p: Partial<DocDate> & { label: string; display: string; precision: DocDate["precision"]; basis: string; from_month: number; to_month: number }): DocDate {
  const d: DocDate = { basis_text: BASIS_TEXT[p.basis] ?? p.basis, ...p };
  d.explain = `${d.display} · from ${d.basis_text}` + (d.corroborated_by ? ` (matches ${BASIS_TEXT[d.corroborated_by.basis] ?? d.corroborated_by.basis})` : "");
  return d;
}

const day = (y: number, m: number, dd: number, basis: string, extra: Partial<DocDate> = {}) =>
  mk({ label: `${y}-${String(m).padStart(2, "0")}-${String(dd).padStart(2, "0")}`, display: `${dd} ${ABBR[m - 1]} ${y}`, precision: "day", basis, day: `${y}-${String(m).padStart(2, "0")}-${String(dd).padStart(2, "0")}`, from_month: ord(y, m), to_month: ord(y, m), ...extra });
const month = (y: number, m: number, basis: string, extra: Partial<DocDate> = {}) =>
  mk({ label: `${y}-${String(m).padStart(2, "0")}`, display: `${ABBR[m - 1]} ${y}`, precision: "month", basis, from_month: ord(y, m), to_month: ord(y, m), ...extra });

/** The automatic (resolver) dates, keyed by the fixture doc ids. */
const AUTO: Record<string, DocDate | null> = {
  "Northwind CIM 2026.pdf": day(2026, 3, 12, "metadata_created", {
    evidence: "2026-03-12T09:14:00Z",
    corroborated_by: { basis: "title", display: "Mar 2026", evidence: "March 2026" },
  }),
  "Management presentation.pptx": day(2026, 6, 30, "text", { evidence: "As at 30 June 2026" }),
  "Tech DD findings.docx": month(2021, 2, "title", {
    evidence: "February 2021",
    note: "the file's own stamp says 22 Jun 2026 — ignored: it records when this file was made (a copy, re-export or template), not the date the document states",
  }),
  "Security assessment — Tessellate.pdf": mk({
    label: "FY2025-26 Q3", display: "Q3 FY2025-26 (Oct–Dec 2025)", precision: "quarter", basis: "title", fiscal: "FY2025-26",
    from_month: ord(2025, 10), to_month: ord(2025, 12), evidence: "Q3 2025-26",
  }),
  "Customer call — Brightwater.md": day(2026, 8, 14, "text", { evidence: "Date: 14 August 2026" }),
  "Customer call — Aldermoor.md": null,
  "Q2 board deck.pdf": mk({ label: "2026-Q2", display: "Q2 2026", precision: "quarter", basis: "title", from_month: ord(2026, 4), to_month: ord(2026, 6), evidence: "Board meeting — Q2 2026",
    candidates: [{ basis: "filename", label: "2026-Q2", display: "Q2 2026", precision: "quarter", evidence: "Q2" }, { basis: "text", label: "2026-05-21", display: "21 May 2026", precision: "day", evidence: "Date: 21 May 2026" }] }),
  "Commercial DD — Ostrander.pdf": day(2020, 11, 15, "filename", { evidence: "201115", candidates: [{ basis: "title", label: "2020", display: "2020", precision: "year", evidence: "2020" }] }),
  "Org chart.xlsx": day(2026, 7, 3, "metadata_created", { evidence: "2026-07-03T11:02:00Z" }),
  "Architecture overview.md": mk({ label: "2024", display: "2024", precision: "year", basis: "title", from_month: ord(2024, 1), to_month: ord(2024, 12), evidence: "Platform architecture 2024" }),
  "SOW — Phase 1 diligence.pdf": mk({ label: "2025", display: "2025", precision: "year", basis: "filename", from_month: ord(2025, 1), to_month: ord(2025, 12), evidence: "2025" }),
  "Interview notes — P. Raman.docx": day(2026, 7, 21, "metadata_created", { evidence: "2026-07-21T16:40:00Z" }),
};

/** A person's corrections (the SOW is pre-corrected so `npm run dev` shows the state). */
const USER: Record<string, DocDate> = {
  "SOW — Phase 1 diligence.pdf": month(2026, 7, "user", { by: "joe", at: "2026-09-28T10:00:00Z", evidence: "Jul 2026" }),
};

// cg380: the pictures' documents carry the dates the app would read from them
if (PIC.on) PIC.docs.forEach((d, i) => (AUTO[d.doc_id] = day(2026, i < 5 ? 11 : 12, i < 5 ? 9 + i * 3 : Math.min(3, i - 4), i % 2 ? "title" : "metadata_created")));
if (PIC.on) PIC.IMPORTED.forEach((n, i) => (AUTO[n] = day(2026, 12, 1 + i, "metadata_created")));

const OLDER_MONTHS = 18;

export function dateOf(docId: string): DocDate | null {
  const u = USER[docId];
  const a = AUTO[docId];
  if (u) return { ...u, automatic: a ? { label: a.label, display: a.display, precision: a.precision, basis: a.basis } : null };
  return a === undefined ? null : a;
}

export function lite(d: DocDate | null): DocDateLite | null {
  return d ? { label: d.label, display: d.display, precision: d.precision, basis: d.basis } : null;
}

export function olderOf(docId: string, docIds: string[]): Older | null {
  const d = dateOf(docId);
  if (!d || d.to_month == null) return null;
  let newest: { id: string; d: DocDate } | null = null;
  for (const id of docIds) {
    const o = dateOf(id);
    if (!o || o.from_month == null || id === docId) continue;
    if (!newest || o.from_month > (newest.d.from_month ?? 0)) newest = { id, d: o };
  }
  if (!newest) return null;
  const gap = (newest.d.from_month ?? 0) - d.to_month;
  if (gap < OLDER_MONTHS) return null;
  const words = gap >= 24 ? `${Math.round(gap / 12)} years` : gap >= 13 ? "over a year" : `${gap} months`;
  return {
    months_behind: gap,
    newest: { doc_id: newest.id, display: newest.d.display },
    about: "Northwind Mobility",
    sentence: `Dated ${d.display} — ${words} older than the newest documents about Northwind Mobility (${newest.d.display}).`,
  };
}

const MON: Record<string, number> = { jan: 1, feb: 2, mar: 3, apr: 4, may: 5, jun: 6, jul: 7, aug: 8, sep: 9, oct: 10, nov: 11, dec: 12 };

/** A tiny version of the engine's parser — enough for the correction flow in the mock. */
export function parseTyped(text: string): DocDate | null {
  const t = text.trim();
  let m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(t);
  if (m) return day(Number(m[1]), Number(m[2]), Number(m[3]), "user", { evidence: t });
  m = /^(\d{4})-(\d{2})$/.exec(t);
  if (m) return month(Number(m[1]), Number(m[2]), "user", { evidence: t });
  m = /^([a-z]{3})[a-z]*\.?,?\s+(\d{4})$/i.exec(t);
  if (m && MON[m[1].toLowerCase()]) return month(Number(m[2]), MON[m[1].toLowerCase()], "user", { evidence: t });
  m = /^q([1-4])\s+(\d{4})$/i.exec(t);
  if (m) {
    const y = Number(m[2]);
    const q = Number(m[1]);
    return mk({ label: `${y}-Q${q}`, display: `Q${q} ${y}`, precision: "quarter", basis: "user", from_month: ord(y, 3 * q - 2), to_month: ord(y, 3 * q), evidence: t });
  }
  m = /^(\d{4})$/.exec(t);
  if (m) return mk({ label: t, display: t, precision: "year", basis: "user", from_month: ord(Number(t), 1), to_month: ord(Number(t), 12), evidence: t });
  return null;
}

export function setDate(docId: string, text: string | null): DocDate | null {
  if (text === null) {
    delete USER[docId];
    return dateOf(docId);
  }
  const d = parseTyped(text);
  if (!d) return null;
  USER[docId] = { ...d, by: "you", at: new Date().toISOString() };
  return dateOf(docId);
}

type Dossier = Record<string, unknown> & {
  name: string;
  entity_type?: string;
  properties: Record<string, unknown>;
  evidence?: { doc_id: string }[];
  documents?: { doc_id: string; source?: string | null }[];
  neighbors?: Record<string, unknown>[];
  property_trust?: Record<string, Record<string, unknown>>;
  property_history?: Record<string, Record<string, unknown>[]>;
};

function newestOf(docIds: string[]): DocDate | null {
  let best: DocDate | null = null;
  for (const id of docIds) {
    const d = dateOf(id);
    if (d && (!best || (d.to_month ?? 0) > (best.to_month ?? 0))) best = d;
  }
  return best;
}

/** The dossier's 2.6 fields: as-of per evidence row, per document, per property value and per
 * history entry; an ended relationship; and one "newer source wins" history. */
export function decorateDossierDates<T extends Dossier>(d: T, allDocIds: string[]): T {
  const out: Dossier = { ...d };
  const olderLine = (id: string) => olderOf(id, allDocIds)?.sentence ?? null;
  out.evidence = (d.evidence ?? []).map((e) => ({ ...e, as_of: lite(dateOf(e.doc_id)), older: olderLine(e.doc_id) }));
  out.documents = (d.documents ?? []).map((x) => ({ ...x, as_of: lite(dateOf(x.doc_id)), older: olderLine(x.doc_id) }));
  const evDocs = [...new Set((d.evidence ?? []).map((e) => e.doc_id))];
  const pt: Record<string, Record<string, unknown>> = { ...(d.property_trust ?? {}) };
  for (const k of Object.keys(pt)) {
    pt[k] = {
      ...pt[k],
      as_of: lite(newestOf(evDocs)),
      sources_as_of: evDocs.filter((id) => dateOf(id)).map((id) => ({ doc_id: id, source: id, display: dateOf(id)!.display })),
    };
  }
  const ph: Record<string, Record<string, unknown>[]> = {};
  for (const [k, list] of Object.entries(d.property_history ?? {})) {
    ph[k] = list.map((h) => ({ ...h, as_of: lite(newestOf((h.doc_ids as string[]) ?? [])) }));
  }
  if (d.name === "Northwind Mobility") {
    // two diligence documents disagree on headcount; the newer one's value is current
    out.properties = { ...d.properties, headcount: "620" };
    pt.headcount = { trust: "auto", independent_sources: 1, as_of: lite(dateOf("Management presentation.pptx")), sources_as_of: [{ doc_id: "Management presentation.pptx", source: "Management presentation.pptx", display: dateOf("Management presentation.pptx")!.display }] };
    ph.headcount = [
      { value: "410", current: false, trust: "auto", time_scope: null, doc_ids: ["Tech DD findings.docx"], as_of: lite(dateOf("Tech DD findings.docx")), current_by: "newer_source" },
      { value: "620", current: true, trust: "auto", time_scope: null, doc_ids: ["Management presentation.pptx"], as_of: lite(dateOf("Management presentation.pptx")), current_by: "newer_source" },
    ];
    const n = out.neighbors ?? d.neighbors ?? [];
    if (n.length) out.neighbors = n.map((x, i) => (i === n.length - 1 ? { ...x, ended: { text: "former" } } : x));
  } else if (d.entity_type === "person" && (d.neighbors ?? []).length > 1) {
    out.neighbors = (d.neighbors ?? []).map((x, i) => (i === 1 ? { ...x, ended: { text: "until 2023", until: "2023" } } : x));
  }
  out.property_trust = pt;
  if (Object.keys(ph).length) out.property_history = ph;
  return out as T;
}
