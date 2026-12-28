// What's missing and what disagrees — the engine's own gap and contradiction reads (GET /v1/gaps,
// GET /v1/contradictions). The brief summarises them; the dossier shows the ones about its entity.

import { insights as api } from "../api";
import { bus, EVENTS } from "../bus";
import { conflictsShown } from "../features";
import type { ContradictionRow, GapRow } from "../types";

class InsightsStore {
  gaps = $state<GapRow[]>([]);
  gapsTotal = $state(0);
  contradictions = $state<ContradictionRow[]>([]);
  status = $state<"idle" | "loading" | "loaded" | "unsupported">("idle");
  private stale = true;
  /** s2: bumped by every read and every project switch; an older reply is dropped */
  seq = 0;

  async load(force = false) {
    if (!force && !this.stale && this.status === "loaded") return;
    if (this.status === "idle") this.status = "loading";
    this.stale = false;
    const my = ++this.seq;
    const [g, c] = await Promise.all([api.gaps(25).catch(() => null), conflictsShown() ? api.contradictions(25).catch(() => null) : null]);
    if (my !== this.seq) return;
    if (!g && !c) {
      this.status = "unsupported";
      return;
    }
    this.gaps = g?.gaps ?? [];
    this.gapsTotal = g?.gaps_total ?? this.gaps.length;
    this.contradictions = c?.contradictions ?? [];
    this.status = "loaded";
  }

  /** Disagreements that are not dated histories (those are a change over time, not a dispute). */
  get disputes(): ContradictionRow[] {
    if (!conflictsShown()) return [];
    return this.contradictions.filter((c) => !c.history);
  }

  gapFor(entityId: string | null | undefined): GapRow | null {
    return entityId ? this.gaps.find((g) => g.entity_id === entityId) ?? null : null;
  }

  contradictionsFor(name: string | null | undefined, type: string | null | undefined): ContradictionRow[] {
    if (!name || !conflictsShown()) return [];
    const n = name.toLowerCase();
    return this.contradictions.filter((c) => (c.name ?? "").toLowerCase() === n && (!type || c.entity_type === type));
  }

  markStale() {
    this.stale = true;
  }
}

export const insightsStore = new InsightsStore();
bus.on(EVENTS.GRAPH_CHANGED, () => insightsStore.markStale());
bus.on(EVENTS.MEMORY_SWITCHED, () => {
  insightsStore.seq++;
  insightsStore.gaps = [];
  insightsStore.contradictions = [];
  insightsStore.status = "idle";
  insightsStore.markStale();
});
