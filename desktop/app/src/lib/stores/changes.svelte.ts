// Incremental refresh: poll GET /v1/changes?since=<head> and publish on the invalidation bus.
//
// Cheap on purpose — one small request, and only when something changed does any screen refetch.
// Backs off while nothing happens (2 s → 5 s → 15 s), stops while the window is hidden (one poll on return), and snaps
// back to 2 s the moment a change lands. The first poll uses a huge `since` so the engine answers
// with just its head (full_refresh) instead of every id it has ever written.

import { api } from "../api";
import { bus, EVENTS, type BusEvent } from "../bus";
import { isHidden } from "../visibleTimer";

const FAST = 2000;
const MEDIUM = 5000;
const SLOW = 15000;
const BASELINE = 2 ** 52;

/** PURE. Which bus events a /changes answer implies. */
export function eventsFor(c: { changed: boolean; full_refresh: boolean; kinds: Record<string, number>; entity_ids?: string[]; relationships?: unknown[]; doc_ids?: string[]; proposal_ids?: string[] }): BusEvent[] {
  if (!c.changed) return [];
  if (c.full_refresh) return [EVENTS.GRAPH_CHANGED, EVENTS.DOCUMENTS_CHANGED, EVENTS.PROPOSALS_CHANGED, EVENTS.SCHEMA_CHANGED];
  const out = new Set<BusEvent>();
  const k = Object.keys(c.kinds ?? {});
  if ((c.entity_ids?.length ?? 0) || (c.relationships?.length ?? 0) || k.some((x) => /^(entity|relationship|merge|alias|retract|redact|prune)/.test(x))) out.add(EVENTS.GRAPH_CHANGED);
  if ((c.doc_ids?.length ?? 0) || k.some((x) => /^(document|chunk|extraction)/.test(x))) out.add(EVENTS.DOCUMENTS_CHANGED);
  if ((c.proposal_ids?.length ?? 0) || k.some((x) => x.startsWith("proposal"))) out.add(EVENTS.PROPOSALS_CHANGED);
  if (k.some((x) => /^(type_|property_|relationship_(added|renamed|retargeted|described|retired)|topology)/.test(x))) out.add(EVENTS.SCHEMA_CHANGED);
  return [...out];
}

/** PURE. The next poll delay given how many polls in a row found nothing. */
export function nextDelay(idlePolls: number): number {
  if (idlePolls < 5) return FAST;
  if (idlePolls < 15) return MEDIUM;
  return SLOW;
}

class ChangesStore {
  head = $state<number | null>(null);
  lastChangeAt = $state<number | null>(null);
  supported = $state(true);
  private idle = 0;
  private timer: ReturnType<typeof setTimeout> | null = null;
  private running = false;
  /** s2: bumped on every reset; a poll begun on the previous project is dropped, never baselined */
  private seq = 0;

  start() {
    if (this.running) return;
    this.running = true;
    if (typeof document !== "undefined") {
      document.addEventListener("visibilitychange", () => {
        if (!document.hidden) this.kick();
      });
    }
    this.schedule(0);
  }

  /** A memory switch or a local write: re-baseline or poll now. */
  reset() {
    this.seq++;
    this.head = null;
    this.idle = 0;
    this.kick();
  }

  kick() {
    this.idle = 0;
    this.schedule(300);
  }

  private schedule(ms: number) {
    if (this.timer) clearTimeout(this.timer);
    this.timer = setTimeout(() => void this.poll(), ms);
  }

  private async poll() {
    // s3a: no request while the window is hidden; the visibilitychange listener (start) polls again at once on return
    if (isHidden()) {
      this.schedule(SLOW); // ask nothing, but look again: a missed "visible" event never stops the loop for good
      return;
    }
    const my = this.seq;
    try {
      const c = await api.changes(this.head ?? BASELINE);
      if (my !== this.seq) return; // reset() has scheduled the next poll
      this.supported = true;
      if (this.head === null) {
        this.head = c.head; // baseline: the screens already loaded fresh data
      } else {
        this.head = c.head;
        const evs = eventsFor(c);
        if (evs.length) {
          this.idle = 0;
          this.lastChangeAt = Date.now();
          for (const e of evs) bus.emit(e, { source: "changes", changes: c });
        } else this.idle++;
        if (c.changed) bus.emit(EVENTS.ACTIVITY_CHANGED, { source: "changes", changes: c });
      }
    } catch (e) {
      if (my !== this.seq) return;
      // An engine without the route, a held memory, a restart: keep polling slowly and quietly.
      if (/404/.test(String((e as Error)?.message ?? e))) this.supported = false;
      this.idle = 20;
    }
    this.schedule(this.supported ? nextDelay(this.idle) : SLOW * 4);
  }
}

export const changesStore = new ChangesStore();
bus.on(EVENTS.MEMORY_SWITCHED, () => changesStore.reset());
