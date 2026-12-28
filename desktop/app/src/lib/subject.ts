// cg26 — the memory's subject, as pure functions: how a WEAK edge (isolated node → subject,
// "appears in <subject>'s documents") is told apart from a fact, and the confirmed line's wording.
// The graph only calls these, so every rule here is testable without a DOM.

import type { SubjectView, ViewEdge } from "./types";

/** "Northwind, NW +2" — the confirmed line's short list. */
export function alsoCalledLine(forms: string[], max = 3): string {
  const f = forms.filter((x) => x && x.trim());
  if (!f.length) return "";
  const head = f.slice(0, max).join(", ");
  return f.length > max ? `${head} +${f.length - max}` : head;
}

/** The engine picked the subject itself (policy), no person confirmed it. */
export function pickedAutomatically(v: SubjectView | null | undefined): boolean {
  return v?.state === "confirmed" && (v.confirmed_by ?? "").startsWith("policy:");
}

// ---- weak links ---------------------------------------------------------------------------------

export function isWeakEdge(e: Pick<ViewEdge, "kind"> | null | undefined): boolean {
  return !!e && e.kind === "weak";
}

/** Everything but weak links — what degree, adjacency, focus and "isolated" are measured on. */
export function factEdges<E extends Pick<ViewEdge, "kind">>(edges: E[]): E[] {
  return edges.filter((e) => !isWeakEdge(e));
}

export function weakEdges<E extends Pick<ViewEdge, "kind">>(edges: E[]): E[] {
  return edges.filter((e) => isWeakEdge(e));
}

/** The one sentence a weak link is ever described with. Never a relationship name. */
export function weakLinkText(subjectName: string | null | undefined): string {
  const n = String(subjectName ?? "").trim();
  return n ? `appears in ${n}'s documents` : "appears in this project's documents";
}

/** the weak link FROM this node (to the subject), if there is one */
export function weakLinkOf(edges: ViewEdge[], id: string): ViewEdge | null {
  return edges.find((e) => isWeakEdge(e) && e.from === id) ?? null;
}

/** A weak link's stroke: dashed, thinner and fainter than any relationship. Pure numbers so the
 * canvas and the tests agree on what "visibly distinct" means. */
export const WEAK_STYLE = { dash: [2, 5] as [number, number], width: 0.8, alpha: 0.55, layoutWeight: 0.15 };
