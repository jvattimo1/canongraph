// Graph 2.0 E2 — the "Upgrade this memory to Graph 2.0" offer on Home. Loads the engine's
// assessment on start and on every memory switch, polls every 3 s while the upgrade (or its undo,
// or the table backfill that follows it) works, and while the engine is still counting the
// decisions Undo would remove (cg165 "building", keeping the last count); tells the graph and the activity feed
// to refresh when it finishes. "Later" hides the offer for this memory on
// this Mac (a per-viewer convenience; the engine keeps offering).

import { bus, EVENTS } from "../bus";
import { clearPoll, pollTimeout } from "../visibleTimer";
import { errorMessage } from "../errors";
import { backfillBusy, g2Busy, graph2Api, mergeStatus, pollDelay, type Graph2Preview, type Graph2Status } from "../graph2";
import { memory } from "./memory.svelte";

const DISMISS_KEY = "cg.graph2.later";

function dismissed(): string[] {
  try {
    const v = JSON.parse(localStorage.getItem(DISMISS_KEY) ?? "[]");
    return Array.isArray(v) ? v : [];
  } catch {
    return [];
  }
}

export class Graph2Store {
  st = $state<Graph2Status | null>(null);
  preview = $state<Graph2Preview | null>(null);
  error = $state<string | null>(null);
  busy = $state<"migrate" | "undo" | null>(null);
  hidden = $state<string[]>(dismissed());
  private timer: ReturnType<typeof setTimeout> | null = null;
  private started = false;
  private wasWorking = false;

  get working(): boolean {
    return g2Busy(this.st) || backfillBusy(this.st);
  }

  get later(): boolean {
    return !!memory.active && this.hidden.includes(memory.active);
  }

  async load() {
    try {
      this.st = mergeStatus(this.st, await graph2Api.status());
      this.error = null;
      const working = this.working;
      if (this.wasWorking && !working) {
        // the switch, its backfill or the undo just finished: everything the graph shows moved
        bus.emit(EVENTS.GRAPH_CHANGED);
        bus.emit(EVENTS.PROPOSALS_CHANGED);
      }
      this.wasWorking = working;
      if (this.st.offer && !this.preview) void this.loadPreview();
    } catch {
      this.st = null;          // an older engine without the route: offer nothing
    }
    this.schedule();
  }

  async loadPreview() {
    try {
      this.preview = await graph2Api.preview();
    } catch {
      /* the offer stands without its detail line */
    }
  }

  start() {
    if (this.started) return;
    this.started = true;
    void this.load();
    bus.on(EVENTS.MEMORY_SWITCHED, () => {
      this.st = null;
      this.preview = null;
      this.wasWorking = false;
      void this.load();
    });
  }

  private schedule() {
    clearPoll(this.timer);
    const ms = this.started ? pollDelay(this.st, this.working) : null;
    if (ms === null) return;
    this.timer = pollTimeout(() => void this.load(), ms);
  }

  async run(op: "migrate" | "undo") {
    if (this.busy) return;
    this.busy = op;
    this.error = null;
    try {
      const r = await graph2Api.start(op);
      if (!r.started && r.state !== "running") this.error = r.reason ?? "It could not start.";
      this.wasWorking = true;
    } catch (e) {
      this.error = errorMessage(e);
    } finally {
      this.busy = null;
      await this.load();
    }
  }

  dismiss() {
    const name = memory.active;
    if (!name) return;
    this.hidden = [...this.hidden.filter((n) => n !== name), name];
    try {
      localStorage.setItem(DISMISS_KEY, JSON.stringify(this.hidden));
    } catch {
      /* private window: hidden for this session only */
    }
  }
}

export const graph2 = new Graph2Store();
