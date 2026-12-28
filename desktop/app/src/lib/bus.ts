// The invalidation bus — the WRITE side of the per-domain store contract, ported from the old
// desktop/ui/app.js with identical semantics:
//   * publishers say WHAT happened, never who should react;
//   * `emit` returns each subscriber's result, so a publisher that must wait for invalidation to
//     land (a memory switch) can `await Promise.all(emit(...))`;
//   * one subscriber throwing or rejecting never stops the others from being told.

export const EVENTS = {
  GRAPH_CHANGED: "graph-changed",
  DOCUMENTS_CHANGED: "documents-changed",
  PROPOSALS_CHANGED: "proposals-changed",
  MEMORY_SWITCHED: "memory-switched",
  // The schema changed (a verb was applied or undone, here or by an agent).
  SCHEMA_CHANGED: "schema-changed",
  // 2.1: anything at all was written — the activity feed and trust meters refresh on it.
  ACTIVITY_CHANGED: "activity-changed",
  // cg151: the last file of an import has been read AND its background reading has finished —
  // stores that slowed their refetching while it ran refresh once more.
  IMPORT_FINISHED: "import-finished",
} as const;

export type BusEvent = (typeof EVENTS)[keyof typeof EVENTS];
type Handler = (detail?: unknown) => unknown;

export function createBus() {
  const subscribers = new Map<string, Handler[]>();

  function on(event: BusEvent, fn: Handler): () => void {
    if (typeof fn !== "function") return () => {};
    const list = subscribers.get(event) ?? [];
    list.push(fn);
    subscribers.set(event, list);
    return () => {
      const l = subscribers.get(event) ?? [];
      const i = l.indexOf(fn);
      if (i >= 0) l.splice(i, 1);
    };
  }

  function emit(event: BusEvent, detail?: unknown): unknown[] {
    const results: unknown[] = [];
    for (const fn of (subscribers.get(event) ?? []).slice()) {
      try {
        const r = fn(detail);
        results.push(
          r && typeof (r as Promise<unknown>).then === "function"
            ? (r as Promise<unknown>).catch((e) => {
                console.error(`bus.emit(${event}): a subscriber rejected`, e);
              })
            : r,
        );
      } catch (e) {
        console.error(`bus.emit(${event}): a subscriber threw`, e);
      }
    }
    return results;
  }

  return { on, emit };
}

export const bus = createBus();
