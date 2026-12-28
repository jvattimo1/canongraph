// CG 2.7 — what an edge IS, drawn and described the same way everywhere: its style class (normal,
// tentative, ended = history, weak = not a fact), the words its hover card says, and the pure
// hit-testing math the canvas uses to find the edge under the pointer. No DOM, no sigma: the canvas
// and the tests share these.

import type { EndedStatus, Trust } from "../types";
import { weakLinkText } from "../subject";

export type EdgeStyleKind = "normal" | "tentative" | "ended" | "weak" | "mention" | "supersedes" | "read";

/** The attributes the canvas keeps on a drawn edge (a subset of ViewEdge, plus the direction). */
export interface EdgeAttrs {
  kind?: string;
  rel?: string;
  trust?: Trust | string | null;
  ended?: EndedStatus | null;
  as_of?: string | null;
  source_count?: number | null;
  documents?: number | null;
  /** a `read` link: Claude's sentence for how the two documents relate */
  statement?: string | null;
}

/** PURE. Which style an edge is drawn in. An ended relation is HISTORY whatever its trust (it is
 * never drawn as a current tentative fact); a weak link is never a relationship. */
export function edgeStyleKind(e: EdgeAttrs | null | undefined): EdgeStyleKind {
  if (!e) return "normal";
  if (e.kind === "weak") return "weak";
  if (e.kind === "mention") return "mention";
  // a newer document version replacing an older one: a link between documents, never a fact
  if (e.kind === "supersedes") return "supersedes";
  // what Claude found reading two documents together: how they relate, or where they disagree
  if (e.kind === "read") return "read";
  if (e.ended) return "ended";
  if (e.trust === "tentative") return "tentative";
  return "normal";
}

/** Tentative: an even dash. Pure numbers so the canvas and the tests agree. */
export const TENTATIVE_STYLE = { dash: [4, 4] as number[], width: 1 };

/** Ended — history: a long-dash-dot, muted toward the canvas, with a small bar across the line at the
 * target end ("it stopped here"). Visibly distinct from tentative (even dash, full tone) and weak
 * (sparse fine dots, faint, no cap). */
export const ENDED_STYLE = { dash: [7, 3, 1.5, 3] as number[], width: 1, mute: 0.55, capHalf: 3.5, capGap: 3 };

/** Supersedes (a newer version replaces an older one): a fine short dash, muted toward the canvas —
 * a link between documents, quieter than any relationship and unlike tentative (even 4-4 dash, full
 * tone), ended (long-dash-dot with a cap) and weak (sparse dots). */
export const SUPERSEDES_STYLE = { dash: [2, 3] as number[], width: 1, mute: 0.5 };

/** PURE. The dash pattern each style draws with; `null` = solid (WebGL). */
export function dashFor(kind: EdgeStyleKind, weakDash: number[]): number[] | null {
  if (kind === "ended") return ENDED_STYLE.dash;
  if (kind === "tentative") return TENTATIVE_STYLE.dash;
  if (kind === "supersedes") return SUPERSEDES_STYLE.dash;
  if (kind === "weak") return weakDash;
  return null;
}

/** Read links (Claude reading two documents together): solid, in the accent tone, a little heavier
 * than a relationship — the links a person most wants to see between documents. */
export const READ_STYLE = { width: 1.2, accentMix: 0.55 };

/** How far a node reading set aside (noise, or a duplicate of a mapped thing) fades toward the canvas. */
export const READ_FADE = 0.72;

/** PURE. Did reading set this node aside: a tagger name it called noise, or a second node for a
 * thing another node already stands for? */
export function readFaded(props: Record<string, unknown> | null | undefined): boolean {
  return !!props && (props["noise (reading)"] === true || typeof props["same as (reading)"] === "string");
}

/** PURE. A read link's kind in words: "depends on", "disagree on a figure". */
export function readRel(rel: string | null | undefined): string {
  const r = String(rel ?? "");
  if (r === "conflict") return "disagree";
  if (r === "same_event") return "describe the same thing";
  if (r === "identity") return "name the same thing";
  if (r === "supersedes") return "replaces";
  return humanRel(r);
}

/** PURE. "works_at" → "works at"; "rel:customer_of" → "customer of". */
export function humanRel(rel: string | null | undefined): string {
  return String(rel ?? "").replace(/^rel:/, "").replace(/_/g, " ").trim() || "related to";
}

/** PURE. "former" · "until 2023" · "left · 2023" — the chip text for an ended relation. */
export function endedText(ended: EndedStatus | null | undefined): string {
  if (!ended) return "";
  const t = String(ended.text ?? "").trim() || "ended";
  return ended.until && !t.includes(ended.until) ? `${t} · ${ended.until}` : t;
}

/** PURE. "former · as of Mar 2026" — the ended chip plus the date of the source that says so. */
export function endedLine(ended: EndedStatus | null | undefined): string {
  const t = endedText(ended);
  if (!t) return "";
  return ended?.as_of ? `${t} · as of ${ended.as_of}` : t;
}

/** PURE. "as of Mar 2026 · 2 sources" — when the edge's newest source is dated. */
export function sourceLine(asOf: string | null | undefined, count: number | null | undefined, noun = "source"): string {
  const parts: string[] = [];
  if (asOf) parts.push(`as of ${asOf}`);
  if (typeof count === "number" && count > 0) parts.push(`${count} ${noun}${count === 1 ? "" : "s"}`);
  return parts.join(" · ");
}

export interface EdgeCard {
  style: EdgeStyleKind;
  /** the relation in words ("works at"); for a weak link, the weak sentence */
  relation: string;
  /** "Dana Reyes → Harbor Analytics" */
  direction: string;
  trust: Trust | null;
  /** "former · as of Mar 2026" when ended */
  ended: string;
  /** "as of Mar 2026 · 2 sources" */
  sources: string;
  /** a caveat line: weak links are "not a fact" */
  note: string;
  /** a weak link can be removed from the card */
  removable: boolean;
}

const TRUSTS = new Set(["confirmed", "agent", "auto", "tentative"]);

/** PURE. Everything the edge hover card says, per edge kind. Names are plain text — the card renders
 * them as text nodes, never markup. */
export function edgeCard(e: EdgeAttrs, fromLabel: string, toLabel: string, subjectName?: string | null): EdgeCard {
  const style = edgeStyleKind(e);
  const direction = `${fromLabel} → ${toLabel}`;
  if (style === "weak") {
    return {
      style,
      relation: weakLinkText(subjectName ?? toLabel),
      direction: `${fromLabel} ··· ${toLabel}`,
      trust: null,
      ended: "",
      sources: sourceLine(e.as_of, e.documents, "document"),
      note: "not a fact — no relationship was found",
      removable: true,
    };
  }
  if (style === "supersedes") {
    return {
      style,
      relation: "replaces",
      direction,
      trust: null,
      ended: "",
      sources: sourceLine(e.as_of, e.source_count),
      note: "a newer version of the same document — not a fact",
      removable: false,
    };
  }
  if (style === "read") {
    return {
      style,
      relation: readRel(e.rel),
      direction: e.rel === "conflict" ? `${fromLabel} ↔ ${toLabel}` : direction,
      trust: null,
      ended: "",
      sources: "",
      note: String(e.statement ?? "").trim() || "found by Claude reading both documents",
      removable: false,
    };
  }
  const trust = e.trust && TRUSTS.has(String(e.trust)) ? (e.trust as Trust) : null;
  return {
    style,
    relation: style === "mention" ? "mentions" : humanRel(e.rel),
    direction,
    trust,
    ended: style === "ended" ? endedLine(e.ended) : "",
    sources: sourceLine(e.as_of, e.source_count),
    note: style === "ended" ? "history — no longer current" : "",
    removable: false,
  };
}

// ---- hit testing ---------------------------------------------------------------------------------

export interface Pt2 {
  x: number;
  y: number;
}

/** PURE. Distance from p to the segment a–b (to the nearer end when p projects outside it). */
export function distToSegment(p: Pt2, a: Pt2, b: Pt2): number {
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  const len2 = dx * dx + dy * dy;
  if (len2 === 0) return Math.hypot(p.x - a.x, p.y - a.y);
  let t = ((p.x - a.x) * dx + (p.y - a.y) * dy) / len2;
  t = Math.max(0, Math.min(1, t));
  return Math.hypot(p.x - (a.x + t * dx), p.y - (a.y + t * dy));
}

export interface Seg {
  id: string;
  a: Pt2;
  b: Pt2;
  /** radius of each end's node on screen: a point on a node is the node's, not the edge's */
  ra?: number;
  rb?: number;
}

/** PURE. The edge under the pointer: the nearest segment within `tol` px, ignoring the part of each
 * segment inside its end nodes (node hover wins there) and anything whose bounding box is further
 * than `tol` away (cheap reject — most edges never reach the distance test). */
export function pickEdge(p: Pt2, segs: Iterable<Seg>, tol = 5): string | null {
  let best: string | null = null;
  let bestD = tol;
  for (const s of segs) {
    if (p.x < Math.min(s.a.x, s.b.x) - tol || p.x > Math.max(s.a.x, s.b.x) + tol) continue;
    if (p.y < Math.min(s.a.y, s.b.y) - tol || p.y > Math.max(s.a.y, s.b.y) + tol) continue;
    if (s.ra && Math.hypot(p.x - s.a.x, p.y - s.a.y) <= s.ra + 1) continue;
    if (s.rb && Math.hypot(p.x - s.b.x, p.y - s.b.y) <= s.rb + 1) continue;
    const d = distToSegment(p, s.a, s.b);
    if (d <= bestD) {
      bestD = d;
      best = s.id;
    }
  }
  return best;
}

/** PURE. Is the segment a–b at least partly inside the viewport (with a margin)? Off-screen edges are
 * never hit-tested. */
export function segVisible(a: Pt2, b: Pt2, width: number, height: number, m = 8): boolean {
  return !((a.x < -m && b.x < -m) || (a.y < -m && b.y < -m) || (a.x > width + m && b.x > width + m) || (a.y > height + m && b.y > height + m));
}

/** PURE. The ended cap: a short bar across the line, just outside the target node. */
export function endCap(a: Pt2, b: Pt2, targetRadius: number, half = ENDED_STYLE.capHalf, gap = ENDED_STYLE.capGap): [Pt2, Pt2] | null {
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  const len = Math.hypot(dx, dy);
  const back = targetRadius + gap;
  if (len < back + 6) return null;
  const ux = dx / len;
  const uy = dy / len;
  const cx = b.x - ux * back;
  const cy = b.y - uy * back;
  return [
    { x: cx - uy * half, y: cy + ux * half },
    { x: cx + uy * half, y: cy - ux * half },
  ];
}

/** PURE. The node whose weak link a "Remove link" takes back: the linked node (`from`), never the
 * subject (`to`) — `POST /api/v1/subject/links/remove {entity_id}` names the node. */
export function weakRemoveTarget(e: { kind?: string; from: string; to: string }): string | null {
  return e.kind === "weak" && e.from ? e.from : null;
}
