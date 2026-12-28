// Positions cached per memory, so reopening a memory is instant instead of a fresh layout.
// Stored as {id: [x, y]} rounded to 0.1 — a 5k-node memory is ~150 KB, well inside localStorage.

export type Positions = Record<string, [number, number]>;

const PREFIX = "cg.layout.v1.";

export function cacheKey(memory: string | null | undefined): string {
  return PREFIX + (memory || "default");
}

export function serialize(pos: Positions): string {
  const out: Positions = {};
  for (const [id, [x, y]] of Object.entries(pos)) {
    if (isFinite(x) && isFinite(y)) out[id] = [Math.round(x * 10) / 10, Math.round(y * 10) / 10];
  }
  return JSON.stringify(out);
}

export function deserialize(raw: string | null): Positions {
  if (!raw) return {};
  try {
    const v = JSON.parse(raw);
    if (!v || typeof v !== "object") return {};
    const out: Positions = {};
    for (const [id, p] of Object.entries(v)) {
      if (Array.isArray(p) && p.length === 2 && isFinite(p[0] as number) && isFinite(p[1] as number)) {
        out[id] = [Number(p[0]), Number(p[1])];
      }
    }
    return out;
  } catch {
    return {};
  }
}

/** Share of `ids` that have a cached position. ≥ 0.9 means the cached layout is reused and only a
 * short settle runs for the newcomers; below that, a full layout runs. */
export function coverage(pos: Positions, ids: string[]): number {
  if (!ids.length) return 1;
  let hit = 0;
  for (const id of ids) if (pos[id]) hit++;
  return hit / ids.length;
}

export function load(memory: string | null | undefined): Positions {
  try {
    return deserialize(localStorage.getItem(cacheKey(memory)));
  } catch {
    return {};
  }
}

export function save(memory: string | null | undefined, pos: Positions): void {
  try {
    localStorage.setItem(cacheKey(memory), serialize(pos));
  } catch {
    /* quota or private mode: the cache is an optimisation, never a requirement */
  }
}
