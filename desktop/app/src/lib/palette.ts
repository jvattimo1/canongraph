// Entity-type palette: 10 perceptually spaced hues (tokens.css --type-0..9), assigned
// DETERMINISTICALLY by hashing the type key — the same type is the same color in every memory,
// every session, every screen, with no registry to keep in sync.

export const PALETTE_SIZE = 10;

/** FNV-1a 32-bit. Stable across platforms and JS engines. */
export function hash32(s: string): number {
  let h = 0x811c9dc5;
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 0x01000193);
  }
  return h >>> 0;
}

/** Common type keys get fixed, maximally spread slots so the types most memories share never
 * collide; any other key is hashed. Still deterministic: the same key is the same colour everywhere. */
export const KNOWN_SLOTS: Record<string, number> = {
  risk: 0,
  location: 1,
  organization: 2,
  metric: 3,
  technology: 4,
  deal: 5,
  person: 6,
  concept: 7,
  product: 8,
  project: 9,
};

export function typeIndex(type: string): number {
  const k = String(type || "entity").toLowerCase();
  if (k in KNOWN_SLOTS) return KNOWN_SLOTS[k];
  return hash32(k) % PALETTE_SIZE;
}

/** The CSS custom property that colors a type. `document` is neutral on purpose. */
export function typeVar(type: string): string {
  if (type === "document") return "--type-document";
  return `--type-${typeIndex(type)}`;
}

/** For style attributes: `color: var(--type-3)`. */
export function typeColorRef(type: string): string {
  return `var(${typeVar(type)})`;
}

/** Types whose stored key is not the plain word a person uses. DISPLAY only — the key is what the
 *  graph stores (existing projects have data under `deal`), so it is never renamed. */
const DISPLAY_WORD: Record<string, string> = { deal: "project" };

export function typeLabel(type: string): string {
  const t = DISPLAY_WORD[String(type || "").toLowerCase()] ?? String(type || "entity").replace(/[_-]+/g, " ").trim();
  return t.charAt(0).toUpperCase() + t.slice(1);
}
