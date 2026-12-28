// W2 — the edge inspector's words. What a clicked link says about itself: the quote or the table
// cell, the document, who added it and when, how sure the memory is, any open conflict. PURE: the
// panel renders these strings as text nodes; nothing here touches the DOM or the engine.

import type { EdgeInspect, EdgeSource, Trust } from "../types";
import { humanRel, readRel } from "./edges";
import { conflictsShown } from "../features";

/** The identity of a link as the inspector asks for it (the engine reads `kind`, `from`, `to`, `rel`). */
export interface EdgeRef {
  kind: string;
  from: string;
  to: string;
  rel?: string | null;
}

/** PURE. The stable key of a link — the inspector shows one at a time and ignores a stale answer. */
export function edgeKey(e: EdgeRef): string {
  return [e.kind, e.from, e.to, e.rel ?? ""].join("\u0000");
}

/** PURE. The headline: "works at" for a relation, "mentions" for a document link, "replaces" for a version. */
export function inspectTitle(d: Pick<EdgeInspect, "kind" | "rel">): string {
  if (d.kind === "mention") return "Mentions";
  if (d.kind === "supersedes") return "Replaces";
  if (d.kind === "weak") return "Appears in its documents";
  if (d.kind === "read") {
    const r = readRel(d.rel);
    return r.charAt(0).toUpperCase() + r.slice(1);
  }
  return humanRel(d.rel);
}

const WHO: Record<string, string> = {
  extraction: "Read by the extractor",
  claude: "Added by Claude",
  curator: "Added by the curator",
  person: "Confirmed by you",
};

/** PURE. "Read by the extractor · 18 Oct 2026" — who added it, and when when we know. */
export function whoLine(s: Pick<EdgeSource, "added_by" | "added_at">): string {
  const kind = s.added_by?.kind ?? "";
  const who = s.added_by?.label && !WHO[kind] ? s.added_by.label : WHO[kind] ?? s.added_by?.label ?? "Added";
  const d = s.added_at ? new Date(s.added_at) : null;
  const when = d && !isNaN(d.getTime()) ? d.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" }) : "";
  return when ? `${who} · ${when}` : who;
}

/** PURE. "Sheet Competitor Scorecard · row 11 · column A" — where in a spreadsheet the quote sits. */
export function cellLine(c: EdgeSource["cell"] | null | undefined): string {
  if (!c) return "";
  const parts: string[] = [];
  if (c.sheet) parts.push(`Sheet ${c.sheet}`);
  if (c.row != null) parts.push(`row ${c.row}`);
  if (c.col) parts.push(`column ${c.col}`);
  return parts.join(" · ");
}

const TRUST: Record<Trust, string> = {
  confirmed: "Confirmed — a person checked it",
  agent: "Added by an agent — not yet checked by a person",
  auto: "Added automatically — passed every check",
  tentative: "Tentative — usable, not yet corroborated",
};

/** PURE. The confidence sentence; "No acceptance recorded" is said, never faked. */
export function trustLine(t: Trust | string | null | undefined): string {
  return t && t in TRUST ? TRUST[t as Trust] : "No acceptance recorded for this link";
}

/** PURE. The basis a document link rests on, in words. */
export function basisLine(s: Pick<EdgeSource, "basis" | "reason">): string {
  return s.reason || (s.basis ? `found as “${s.basis}”` : "");
}

/** PURE. "2 open conflicts" / "No open conflict" — K1's status for either end. Empty (the inspector
 * shows no line) while the Conflicts feature is switched off. */
export function conflictLine(c: EdgeInspect["conflicts"] | null | undefined): string {
  if (!conflictsShown()) return "";
  const n = c?.open ?? 0;
  if (!n) return "No open conflict";
  const m = c!.items[0]?.measure;
  return `${n} open conflict${n === 1 ? "" : "s"}${m ? ` · ${m}` : ""}`;
}

/** PURE. "Showing 8 of 31 passages" when the engine capped the list. */
export function supportLine(d: Pick<EdgeInspect, "supports" | "sources" | "truncated" | "kind">): string {
  const noun = d.kind === "mention" ? "passage" : "source";
  const pl = (n: number) => `${n} ${noun}${n === 1 ? "" : "s"}`;
  if (!d.supports) return d.kind === "supersedes" ? "" : `No ${noun}s recorded`;
  return d.truncated ? `Showing ${d.sources.length} of ${pl(d.supports)}` : pl(d.supports);
}
