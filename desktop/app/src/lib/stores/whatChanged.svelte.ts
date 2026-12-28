// cg49 — the "What changed" cards' state: the newest imports with their change sets
// (GET /v1/what-changed/imports). Reloads when documents or the graph change (debounced — an
// import moves both many times), and when the memory switches.

import { bus, EVENTS } from "../bus";
import { errorMessage, parseCallError } from "../errors";
import { failureOf, isUpdating, NOTE_STILL, NOTE_UPDATING, QuietRetry } from "../calm";
import { quiet } from "../quiet";
import { whatChangedApi, type ChangeSet } from "../whatChanged";

type Load = "idle" | "loading" | "loaded" | "error";

export class WhatChangedStore {
  status = $state<Load>("idle");
  imports = $state<ChangeSet[]>([]);
  checked = $state(true);
  supported = $state<boolean | null>(null);
  error = $state<string | null>(null);
  /** a small quiet line when the cards are the last ones known and a refresh is under way */
  note = $state<string | null>(null);
  private retry = new QuietRetry(() => this.load());
  private started = false;

  get latest(): ChangeSet | null {
    return this.imports[0] ?? null;
  }

  async load() {
    if (this.status === "idle") this.status = "loading";
    try {
      const r = await whatChangedApi.imports(5);
      this.imports = r.imports ?? [];
      this.note = isUpdating(r) ? NOTE_UPDATING : null;
      this.retry.reset();
      this.checked = r.conflicts_checked !== false;
      this.supported = true;
      this.status = "loaded";
      this.error = null;
    } catch (e) {
      if (parseCallError(e).status === 404) {
        this.supported = false;            // an older engine: no cards, no error
        this.status = "loaded";
      } else {
        const how = failureOf(e, this.imports.length > 0);
        if (how === "keep") {
          this.note = NOTE_STILL; // keep the cards we have
          this.retry.schedule();
        } else if (how === "wait") {
          this.status = "loaded"; // nothing to show yet; the cards appear when the answer comes
          this.note = NOTE_STILL;
          this.retry.schedule();
        } else {
          this.status = "error";
          this.error = errorMessage(e);
        }
      }
    }
  }

  /** Start once: load now, and again shortly after documents / the graph / the memory change. */
  start() {
    if (this.started) return;
    this.started = true;
    void this.load();
    // cg151: folded by `quiet` — at most once every 30 s while an import runs, never two at once,
    // and one last refresh when the import finishes (see lib/quiet.ts)
    const later = () => quiet("whatChanged", () => this.load(), 1500);
    bus.on(EVENTS.DOCUMENTS_CHANGED, later);
    bus.on(EVENTS.GRAPH_CHANGED, later);
    bus.on(EVENTS.MEMORY_SWITCHED, () => {
      this.retry.reset();
      this.note = null;
      this.imports = [];
      this.status = "idle";
      void this.load();
    });
  }
}

export const whatChanged = new WhatChangedStore();
