// Graph 2.0 K1 — the pure helpers behind Settings → Projects → Source authority. The engine owns
// the rule (canongraph/conflicts/authority.py): when two sources of different rank disagree on the
// same figure for the same period and basis, the higher one stands — unless the gap is material.
import type { SourceAuthoritySetting } from "./types";

/** PURE. The order with `key` moved one place up (-1) or down (+1); unchanged at the ends. */
export function move(order: string[], key: string, by: -1 | 1): string[] {
  const i = order.indexOf(key);
  const j = i + by;
  if (i < 0 || j < 0 || j >= order.length) return order;
  const out = order.slice();
  [out[i], out[j]] = [out[j], out[i]];
  return out;
}

/** PURE. Add a class at the bottom (once); remove one. */
export function add(order: string[], key: string): string[] {
  return order.includes(key) ? order : [...order, key];
}
export function remove(order: string[], key: string): string[] {
  return order.filter((k) => k !== key);
}

/** PURE. The classes not in the order (offered to add), in the engine's listing order. */
export function unranked(s: SourceAuthoritySetting | null | undefined): { key: string; label: string }[] {
  if (!s) return [];
  return s.classes.filter((c) => !s.order.includes(c.key));
}

/** PURE. A label for a key ("crm_export" -> its label, else the key spelt out). */
export function labelOf(s: SourceAuthoritySetting | null | undefined, key: string): string {
  return s?.classes.find((c) => c.key === key)?.label ?? key.replace(/_/g, " ");
}

/** PURE. "Above 5 %: the person decides" — the material-gap line. */
export function gapLine(gap: number | null | undefined): string {
  const g = Math.round((gap ?? 0.05) * 1000) / 10;
  return `Figures more than ${g}% apart always come to you, whatever their sources.`;
}

/** PURE. Where the order in force came from. */
export function basisLine(s: SourceAuthoritySetting | null | undefined): string {
  if (!s) return "";
  const kind = s.kind === "deal_flow" ? "project flow" : "a data room";
  if (s.basis === "user") return `Set${s.set_by ? ` by ${s.set_by}` : " by you"}.`;
  return `The default for ${kind}.`;
}

/** PURE. Has the order (or gap) been changed from what the engine holds? */
export function dirty(s: SourceAuthoritySetting | null | undefined, order: string[], gap: number): boolean {
  if (!s) return false;
  return s.order.join("|") !== order.join("|") || Math.abs((s.material_gap ?? 0.05) - gap) > 1e-9;
}
