// cg70 — state behind the "Since you were last here" card. First visit to a memory: remember where it
// stands now and show nothing. Later visits: the digest since the remembered event. "Got it" moves the
// baseline to the newest event, so the card goes away until something else arrives.

import { bus, EVENTS } from "../bus";
import { errorMessage, parseCallError } from "../errors";
import { sinceApi, readSeen, sinceHasNews, writeSeen, type SinceDigest } from "../since";
import { memory } from "./memory.svelte";

export class SinceStore {
  digest = $state<SinceDigest | null>(null);
  status = $state<"idle" | "loading" | "loaded" | "error">("idle");
  error = $state<string | null>(null);
  private for_ = "";
  private seq = 0;
  private started = false;

  get show(): boolean {
    return this.status === "loaded" && sinceHasNews(this.digest);
  }

  async load() {
    const mem = memory.active;
    if (!mem) return;
    const my = ++this.seq;
    this.for_ = mem;
    try {
      const seen = readSeen(mem);
      if (seen == null) {
        const h = await sinceApi.head();
        if (my !== this.seq) return;
        writeSeen(mem, h.head);
        this.digest = null;
        this.status = "loaded";
        return;
      }
      const d = await sinceApi.digest(seen);
      if (my !== this.seq) return;
      this.digest = d;
      this.status = "loaded";
      this.error = null;
    } catch (e) {
      if (my !== this.seq) return;
      if (parseCallError(e).status === 404) {
        this.digest = null;
        this.status = "loaded"; // an older engine: no card
      } else {
        this.status = "error";
        this.error = errorMessage(e);
      }
    }
  }

  start() {
    if (this.started) return;
    this.started = true;
    bus.on(EVENTS.MEMORY_SWITCHED, () => {
      this.digest = null;
      this.status = "idle";
      void this.load();
    });
  }

  /** "Got it": the baseline moves to the newest event; the card goes. */
  dismiss() {
    const head = this.digest?.head_event_id;
    if (this.for_ && typeof head === "number") writeSeen(this.for_, head);
    this.digest = null;
  }
}

export const since = new SinceStore();
