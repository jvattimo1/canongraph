// Pure citation helpers for Ask: what a passage cites, where clicking it lands, which words to
// mark amber, and which graph entities each numbered card lights up.

import type { Mention, Passage, ViewNode } from "./types";
import { baseName } from "./format";

export function citationBits(p: Passage): string[] {
  const bits: string[] = [];
  if (p.page !== null && p.page !== undefined) bits.push(`p. ${p.page}`);
  // a heading that only repeats the document's name says nothing about where in it
  const plain = (s: string) => s.replace(/\.[a-z0-9]{1,5}$/i, "").replace(/[\W_]+/g, " ").trim().toLowerCase();
  const path = p.heading_path ? String(p.heading_path).split(" > ") : [];
  if (path.length && plain(path[0]) === plain(citationSource(p))) path.shift();
  if (path.length) bits.push(path.join(" > "));
  return bits;
}

export function citationSource(p: Passage): string {
  if (p.source) return baseName(String(p.source));
  return p.doc_id ? String(p.doc_id) : "unknown source";
}

export interface CitationTarget {
  docId: string;
  charStart?: number;
  charEnd?: number;
}

/** Only a VERIFIED span (`cited === true`) opens at a highlight; otherwise the document top. */
export function citationTarget(p: Passage): CitationTarget | null {
  if (!p.doc_id) return null;
  const span = p.cited === true && typeof p.char_start === "number" && typeof p.char_end === "number";
  return span ? { docId: p.doc_id, charStart: p.char_start!, charEnd: p.char_end! } : { docId: p.doc_id };
}

export function mentionIds(mentions: Mention[] | null | undefined): string[] {
  if (!Array.isArray(mentions)) return [];
  return mentions.map((m) => m?.id).filter((id): id is string => typeof id === "string" && !!id);
}

/** card index (0-based) → entity ids it mentions, de-duplicated, in order. */
export function cardEntities(passages: Passage[]): string[][] {
  return passages.map((p) => Array.from(new Set(mentionIds(p.mentions))));
}

/** The union of every card's mentions, in first-seen order. */
export function citedEntityIds(passages: Passage[]): string[] {
  const seen = new Set<string>();
  for (const ids of cardEntities(passages)) for (const id of ids) seen.add(id);
  return Array.from(seen);
}

/** Which cards cite a given entity — the reverse map, for "this node is cited by [2] [5]". */
export function cardsCiting(passages: Passage[], entityId: string): number[] {
  const out: number[] = [];
  cardEntities(passages).forEach((ids, i) => {
    if (ids.includes(entityId)) out.push(i);
  });
  return out;
}

/** When the engine links no entities to a passage (search `mentions` is empty whenever documents
 * carry no entity links — which is every document the bundled extractor has read), fall back to
 * the graph's own entity names found verbatim in the passage. Marked `inferred` so the UI can say
 * so. Longest names first, whole words, no overlaps; documents never count. */
export function inferMentions(text: string, nodes: { id: string; type: string; label: string }[], max = 12): Mention[] {
  const src = String(text || "");
  if (!src) return [];
  const cands = nodes
    .filter((n) => n.type !== "document" && n.label && n.label.length >= 3)
    .sort((a, b) => b.label.length - a.label.length);
  const taken: [number, number][] = [];
  const out: Mention[] = [];
  const lower = src.toLowerCase();
  for (const n of cands) {
    const needle = n.label.toLowerCase();
    let from = 0;
    while (from <= lower.length) {
      const i = lower.indexOf(needle, from);
      if (i < 0) break;
      const j = i + needle.length;
      const before = i === 0 ? " " : lower[i - 1];
      const after = j >= lower.length ? " " : lower[j];
      const boundary = !/[\p{L}\p{N}]/u.test(before) && !/[\p{L}\p{N}]/u.test(after);
      if (boundary && !taken.some(([a, b]) => i < b && j > a)) {
        taken.push([i, j]);
        out.push({ id: n.id, name: n.label, type: n.type, inferred: true });
        break;
      }
      from = i + 1;
    }
    if (out.length >= max) break;
  }
  return out;
}

// ---- query-term marking ----------------------------------------------------------------------
//
// The engine returns the passage's span in the DOCUMENT, not which words inside it matched. Until it
// does, the amber marker is placed on the query's content words, case-insensitively, on word
// boundaries — never on stopwords, which would paint half the paragraph.

const STOP = new Set(
  (
    "a an and are as at be but by do does did for from has have how i in is it its of on or our " +
    "that the their them there these they this to was were what when where which who whom why " +
    "will with would you your about any can could into than then we us me my know tell show"
  ).split(" "),
);

export function queryTerms(query: string): string[] {
  const terms = String(query || "")
    .toLowerCase()
    .split(/[^\p{L}\p{N}]+/u)
    .filter((t) => t.length >= 3 && !STOP.has(t));
  return Array.from(new Set(terms)).sort((a, b) => b.length - a.length);
}

export interface Segment {
  text: string;
  hit: boolean;
}

function escapeRe(s: string): string {
  return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

export function highlightSegments(text: string, query: string): Segment[] {
  const src = String(text ?? "");
  const terms = queryTerms(query);
  if (!src || !terms.length) return [{ text: src, hit: false }];
  // Prefix match on the term so "acquire" also marks "acquisition"'s stem-sharing forms.
  const re = new RegExp(`\\b(${terms.map((t) => escapeRe(t.length > 5 ? t.slice(0, t.length - 2) : t)).join("|")})[\\p{L}\\p{N}]*`, "giu");
  const out: Segment[] = [];
  let last = 0;
  for (const m of src.matchAll(re)) {
    const i = m.index ?? 0;
    if (i > last) out.push({ text: src.slice(last, i), hit: false });
    out.push({ text: m[0], hit: true });
    last = i + m[0].length;
  }
  if (last < src.length) out.push({ text: src.slice(last), hit: false });
  return out.length ? out : [{ text: src, hit: false }];
}

/** PURE. Segments from engine-supplied spans (matched_terms), merged and clipped to the text. */
export function segmentsFromSpans(text: string, spans: { start: number; end: number }[] | null | undefined): Segment[] {
  const src = String(text ?? "");
  const list = (spans ?? [])
    .map((s) => [Math.max(0, s.start), Math.min(src.length, s.end)] as [number, number])
    .filter(([a, b]) => b > a)
    .sort((x, y) => x[0] - y[0]);
  const merged: [number, number][] = [];
  for (const [a, b] of list) {
    const last = merged[merged.length - 1];
    if (last && a <= last[1]) last[1] = Math.max(last[1], b);
    else merged.push([a, b]);
  }
  if (!merged.length) return [{ text: src, hit: false }];
  const out: Segment[] = [];
  let pos = 0;
  for (const [a, b] of merged) {
    if (a > pos) out.push({ text: src.slice(pos, a), hit: false });
    out.push({ text: src.slice(a, b), hit: true });
    pos = b;
  }
  if (pos < src.length) out.push({ text: src.slice(pos), hit: false });
  return out;
}

/** Split a document window into before / span / after around a full-body highlight. */
export function spanSegments(
  text: string,
  baseOffset: number,
  start: number,
  end: number,
): { before: string; span: string; after: string } {
  const len = text.length;
  const s = Math.max(0, Math.min(len, start - baseOffset));
  const e = Math.max(s, Math.min(len, end - baseOffset));
  return { before: text.slice(0, s), span: text.slice(s, e), after: text.slice(e) };
}

// ---- synthesized answer (Phase 5) ------------------------------------------------------------
//
// The local model's answer will carry `[n]` markers that refer to the numbered cards. Parsing lives
// here now so the answer block can be inserted above the cards without redesigning anything.

export interface AnswerPart {
  text: string;
  cite: number | null; // 1-based card number, or null for prose
}

export function parseAnswerMarkers(sentence: string, cardCount: number): AnswerPart[] {
  const out: AnswerPart[] = [];
  const re = /\[(\d{1,3})\]/g;
  let last = 0;
  for (const m of sentence.matchAll(re)) {
    const i = m.index ?? 0;
    if (i > last) out.push({ text: sentence.slice(last, i), cite: null });
    const n = Number(m[1]);
    // A marker pointing past the cards is shown as plain text: never a link to nothing.
    out.push(n >= 1 && n <= cardCount ? { text: `[${n}]`, cite: n } : { text: m[0], cite: null });
    last = i + m[0].length;
  }
  if (last < sentence.length) out.push({ text: sentence.slice(last), cite: null });
  return out;
}

// ---- empty-state teaching --------------------------------------------------------------------

/** Three example questions generated from the memory's own most-connected entities. */
export function suggestQuestions(nodes: ViewNode[], degree: (id: string) => number): string[] {
  const ents = nodes
    .filter((n) => n.type !== "document" && n.label)
    .map((n) => ({ n, d: degree(n.id) }))
    .sort((a, b) => b.d - a.d || a.n.label.localeCompare(b.n.label));
  if (!ents.length) return [];
  const pick = (pred: (t: string) => boolean) => ents.find((e) => pred(e.n.type))?.n;
  const person = pick((t) => /person|people|contact|executive/.test(t));
  const org = pick((t) => /org|company|customer|vendor|firm/.test(t));
  const top = ents[0].n;
  const second = ents.find((e) => e.n.id !== top.id && e.n.type !== top.type)?.n ?? ents[1]?.n;
  const qs: string[] = [];
  qs.push(`What do we know about ${top.label}?`);
  if (person) qs.push(`What is ${person.label}'s role, and who do they work with?`);
  if (org && org.id !== top.id) qs.push(`What risks have been raised about ${org.label}?`);
  if (second && qs.length < 3) qs.push(`How is ${top.label} connected to ${second.label}?`);
  const risk = pick((t) => /risk|issue/.test(t));
  if (risk && qs.length < 3) qs.push(`Which documents mention ${risk.label}?`);
  return Array.from(new Set(qs)).slice(0, 3);
}
