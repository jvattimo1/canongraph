// CG 2.6 — document dates: the engine gives every document one "as of" date (from its metadata,
// title, file name or text — canongraph/docdates) and badges a document "older — may be out of
// date" when it is far behind the newest documents about the same things. These are the pure
// helpers the Library, the dossier and Ask share, plus the one write (a person's correction).
import { call } from "./api";
import type { DocDate, DocDateLite, DocDateResult, DocumentRow, Passage } from "./types";

const enc = encodeURIComponent;

export const BASIS_TEXT: Record<string, string> = {
  metadata_created: "the file's creation date",
  metadata_modified: "the file's last-modified date",
  title: "the title / cover",
  filename: "the file name",
  text: "a date the document states",
  user: "set by you",
};

export const PRECISION_TEXT: Record<string, string> = {
  day: "day",
  month: "month",
  quarter: "quarter",
  half: "half-year",
  year: "year",
};

/** "Feb 2021", or "Undated". */
export function asOfLabel(d: DocDateLite | null | undefined): string {
  return d?.display || "Undated";
}

/** "as of Feb 2021" — for a fact card; "" when undated (say nothing rather than guess). */
export function asOfPhrase(d: DocDateLite | null | undefined): string {
  return d?.display ? `as of ${d.display}` : "";
}

/** Where the date came from, in words. */
export function basisText(d: DocDate | DocDateLite | null | undefined): string {
  if (!d) return "";
  const full = d as DocDate;
  return full.basis_text || BASIS_TEXT[String(d.basis ?? "")] || String(d.basis ?? "");
}

/** One line: "Feb 2021 · month · from the file name". */
export function dateLine(d: DocDate | null | undefined): string {
  if (!d) return "Undated — nothing in the file, its name or its text dates it";
  const parts = [d.display, PRECISION_TEXT[d.precision] ?? d.precision];
  const b = basisText(d);
  if (b) parts.push(d.basis === "user" ? b : `from ${b}`);
  return parts.join(" · ");
}

/** The tooltip: the explanation, the corroboration and the note, one per line. */
export function dateDetail(d: DocDate | null | undefined): string {
  if (!d) return dateLine(d);
  const lines = [d.explain || dateLine(d)];
  if (d.corroborated_by) lines.push(`Matches ${BASIS_TEXT[d.corroborated_by.basis] ?? d.corroborated_by.basis} (${d.corroborated_by.display})`);
  if (d.evidence) lines.push(`Read from: ${d.evidence}`);
  if (d.note) lines.push(d.note);
  if (d.automatic && d.basis === "user") lines.push(`Automatic date was ${d.automatic.display}`);
  return lines.join("\n");
}

export type DateFilter = "all" | "older" | "undated" | "dated";

export function matchesDateFilter(d: DocumentRow, f: DateFilter): boolean {
  switch (f) {
    case "older":
      return !!d.older;
    case "undated":
      return !d.as_of;
    case "dated":
      return !!d.as_of;
    default:
      return true;
  }
}

/** Newest first; undated documents sort last; ties by name. Uses the interval END so a
 * year-precise "2025" sorts after "Mar 2025" (the engine's own ordering). */
export function compareByDate(a: DocumentRow, b: DocumentRow): number {
  const ka = dateKey(a.as_of);
  const kb = dateKey(b.as_of);
  if (ka === null && kb === null) return a.doc_id.localeCompare(b.doc_id);
  if (ka === null) return 1;
  if (kb === null) return -1;
  if (ka !== kb) return kb - ka;
  return a.doc_id.localeCompare(b.doc_id);
}

function dateKey(d: DocDate | null | undefined): number | null {
  if (!d) return null;
  if (typeof d.to_month === "number") return d.to_month * 100 + (d.day ? Number(d.day.slice(8, 10)) : 99);
  // an engine that sends no ordinals: the label sorts lexically ("2021-02" < "2026-03-03")
  const m = /^(\d{4})(?:-(\d{2}))?/.exec(d.label ?? "");
  return m ? (Number(m[1]) * 12 + (m[2] ? Number(m[2]) - 1 : 11)) * 100 : null;
}

export function dateCounts(docs: DocumentRow[]): { dated: number; undated: number; older: number } {
  let dated = 0;
  let older = 0;
  for (const d of docs) {
    if (d.as_of) dated++;
    if (d.older) older++;
  }
  return { dated, undated: docs.length - dated, older };
}

/** 1-based numbers of the cited passages whose source is badged older — the engine's list when it
 * sent one, else read off the passages the answer cites. */
export function olderCitations(passages: Passage[], cited: number[], engine?: number[] | null): number[] {
  if (engine && engine.length) return [...engine].sort((a, b) => a - b);
  return [...new Set(cited)].filter((n) => !!passages[n - 1]?.older).sort((a, b) => a - b);
}

/** "[2] is from an older document (Feb 2021) — may be out of date." */
export function olderNote(passages: Passage[], nums: number[]): string {
  if (!nums.length) return "";
  const refs = nums.map((n) => {
    const d = passages[n - 1]?.as_of?.display;
    return `[${n}]${d ? ` (${d})` : ""}`;
  });
  const many = nums.length > 1;
  return `${refs.join(", ")} ${many ? "are" : "is"} from ${many ? "older documents" : "an older document"} — may be out of date.`;
}

export const dateApi = {
  /** A person's correction: any text they type ("Feb 2021", "2021-02-15", "Q3 2025-26"). */
  set: (docId: string, date: string) => call<DocDateResult>(`/api/v1/documents/${enc(docId)}/date`, { date }),
  /** Back to the automatic date. */
  revert: (docId: string) => call<DocDateResult>(`/api/v1/documents/${enc(docId)}/date`, { revert: true }),
};
