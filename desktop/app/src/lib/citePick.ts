// cg324 — a citation made from a search result. PURE.
import { baseName } from "./format";
import type { Passage } from "./types";
import type { Cite } from "./workspace";

export const QUOTE_MAX = 400;

/** PURE. The words of a passage, cut at a sentence end near 300 characters: a quote short enough to be exact and long
 *  enough to find. The engine checks it is in the document, word for word, when the section is saved. */
export function quoteOf(text: string, max = 300): string {
  const t = String(text ?? "").replace(/\s+/g, " ").trim();
  if (t.length <= max) return t;
  const cut = t.slice(0, max);
  const end = Math.max(cut.lastIndexOf(". "), cut.lastIndexOf("; "), cut.lastIndexOf("? "));
  return (end > 60 ? cut.slice(0, end + 1) : cut.slice(0, Math.max(cut.lastIndexOf(" "), 60))).trim();
}

/** PURE. Where in the document, as a person says it: "p. 4, Customers". */
export function locatorOf(p: Pick<Passage, "page" | "heading_path">): string {
  const bits: string[] = [];
  if (p.page !== null && p.page !== undefined) bits.push(`p. ${p.page}`);
  if (p.heading_path) bits.push(String(p.heading_path).split(">").pop()!.trim());
  return bits.join(", ").slice(0, 120);
}

export function citeFromPassage(p: Passage): Cite {
  return { doc_id: String(p.doc_id ?? ""), ...(locatorOf(p) ? { locator: locatorOf(p) } : {}), quote: quoteOf(p.text), name: baseName(String(p.source ?? p.doc_id ?? "")) };
}
