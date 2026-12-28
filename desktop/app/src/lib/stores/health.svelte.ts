// cg35 — the health snapshot, polled every 60 s (never more often: the engine only recomputes it on
// its own timer), backed off on errors with the app's SingleFlight. Fixes run here so the dot and
// the panel see the same state.

import { SingleFlight } from "../backoff";
import { clearPoll, pollTimeout } from "../visibleTimer";
import { errorMessage } from "../errors";
import {
  healthApi, mergeProblems, mergedStatus, unwatched,
  type HealthFix, type HealthSnapshot, type HealthStatus, type HealthSignal,
} from "../health";
import { watch, type WatchView } from "../watch";

export const HEALTH_POLL_MS = 60_000;

type FixState = { state: "running" } | { state: "done"; result: unknown } | { state: "error"; error: string };

class HealthStore {
  snap = $state<HealthSnapshot | null>(null);
  watches = $state<WatchView[]>([]);
  error = $state<string | null>(null);
  fixes = $state<Partial<Record<HealthFix, FixState>>>({});
  private timer: ReturnType<typeof setTimeout> | null = null;
  private running = false;
  private flight = new SingleFlight(() => this.load());

  get status(): HealthStatus | null {
    return mergedStatus(this.snap, this.watches);
  }
  get problems(): HealthSignal[] {
    return mergeProblems(this.snap, this.watches);
  }

  private async load(): Promise<boolean> {
    try {
      this.snap = await healthApi.get();
      this.error = null;
    } catch (e) {
      this.error = errorMessage(e);
      return false;
    }
    try {
      this.watches = (await watch.list()).watches ?? [];
    } catch {
      /* the watch list is best-effort (the shell owns it) */
    }
    return true;
  }

  /** Fetch now (a person opened the panel, or a fix finished). */
  refresh(): Promise<void> {
    return this.flight.request(true);
  }

  start() {
    if (this.running) return;
    this.running = true;
    const tick = () => {
      void this.flight.request();
      this.timer = pollTimeout(tick, HEALTH_POLL_MS);
    };
    tick();
  }

  stop() {
    this.running = false;
    clearPoll(this.timer);
    this.timer = null;
  }

  async fix(fix: HealthFix) {
    this.fixes = { ...this.fixes, [fix]: { state: "running" } };
    try {
      let result: unknown;
      if (fix === "reconnect_source") {
        const ws = unwatched((await watch.list()).watches);
        for (const w of ws) await watch.resume(w.id);
        result = { resumed: ws.length };
      } else {
        result = await healthApi.fix(fix);
      }
      this.fixes = { ...this.fixes, [fix]: { state: "done", result } };
    } catch (e) {
      this.fixes = { ...this.fixes, [fix]: { state: "error", error: errorMessage(e) } };
    }
    await this.refresh();
  }
}

export const healthStore = new HealthStore();
