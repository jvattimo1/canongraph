// Where each document of the ACTIVE memory lives on this Mac (GET /api/v1/sources), for the
// Library's "watched from …" badge. Reloaded when the memory changes and, throttled, whenever the
// folder watcher reports an ingest / move / missing file.

import { bus, EVENTS } from "../bus";
import { hasTauri } from "../transport";
import { homeFromInboxRoot, inbox, sources, watch, type DocumentSource } from "../watch";

const RELOAD_ON: ReadonlySet<string> = new Set(["ingested", "moved", "missing"]);

class SourcesStore {
  byDoc = $state<Record<string, DocumentSource>>({});
  home = $state<string | null>(null);
  private started = false;
  private timer: ReturnType<typeof setTimeout> | null = null;

  /** Idempotent: the first caller wires the listeners and loads. */
  ensure() {
    if (this.started) return;
    this.started = true;
    bus.on(EVENTS.MEMORY_SWITCHED, () => void this.load());
    try {
      watch.onActivity((a) => {
        if (RELOAD_ON.has(a.kind)) this.soon();
      });
    } catch {
      /* no transport event support (tests) */
    }
    void this.load();
  }

  private soon() {
    if (this.timer) return;
    this.timer = setTimeout(() => {
      this.timer = null;
      void this.load();
    }, 800);
  }

  async load() {
    try {
      const res = await sources.list();
      this.byDoc = res?.sources ?? {};
    } catch {
      this.byDoc = {}; // an engine without the route (older build): no badges, nothing broken
    }
    if (this.home == null) {
      try {
        this.home = homeFromInboxRoot((await inbox.status())?.root) ?? (hasTauri() ? null : "/Users/demo");
      } catch {
        this.home = null;
      }
    }
  }
}

export const sourcesStore = new SourcesStore();
