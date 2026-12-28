// cg151 — how a screen behaves while CanonGraph is busy (an import is running and the engine is
// slow). Three rules, shared by every store that reads whole-project data:
//   1. A screen that already has data keeps it and shows a small quiet note.
//   2. A screen with no data yet shows a calm waiting state, never a red error.
//   3. It asks again by itself (5 s, 10 s, 20 s, then every 30 s); "Try again" stays as well.
// Nothing here puts a route, an address or a number of seconds in front of the person.

import { isEngineBusy, isUnreachable } from "./errors";
import { clearPoll, pollTimeout } from "./visibleTimer";

export const NOTE_UPDATING = "Updating…";
export const NOTE_STILL = "Still updating — CanonGraph is working through your files";
export const WAIT_TITLE = "CanonGraph is working through your files";
export const WAIT_BODY = "This will fill in on its own. Nothing is lost.";

/** What a failed or slow read means for the screen. */
export type Outcome = "keep" | "wait" | "error";

/** PURE. `keep`: busy, and the screen has data. `wait`: busy, no data yet. `error`: a real failure. */
export function failureOf(e: unknown, hasData: boolean): Outcome {
  if (!isEngineBusy(e) && !isUnreachable(e)) return "error";
  return hasData ? "keep" : "wait";
}

/** PURE. The engine answered with its last value and says it is refreshing it. */
export function isUpdating(res: unknown): boolean {
  return !!res && typeof res === "object" && (res as { updating?: unknown }).updating === true;
}

/** PURE. Wait before automatic try number `n` (1-based): 5 s, 10 s, 20 s, then every 30 s. */
export function waitDelay(n: number): number {
  if (n <= 0) return 0;
  return Math.min(30_000, 5_000 * 2 ** (n - 1));
}

/** PURE. "412 of 803 files in", or null when no import is running. */
export function importLine(done: number, total: number): string | null {
  if (!(total > 0) || done >= total) return null;
  return `${done} of ${total} ${total === 1 ? "file" : "files"} in`;
}

/** One quiet retry timer. `schedule()` after each busy answer; `reset()` on success; `cancel()` when
 * the screen is left. Never stacks two timers. */
export class QuietRetry {
  private timer: ReturnType<typeof setTimeout> | null = null;
  private n = 0;
  constructor(private run: () => unknown, private delay: (n: number) => number = waitDelay) {}

  get scheduled(): boolean {
    return this.timer != null;
  }

  /** `ms` (cg163): ask again after exactly this long (an engine's `retry_after`) instead of the
   * backoff. */
  schedule(ms?: number): void {
    if (this.timer) return;
    this.n++;
    const wait = typeof ms === "number" && ms >= 0 ? ms : this.delay(this.n);
    this.timer = pollTimeout(() => {
      this.timer = null;
      try {
        const r = this.run();
        if (r && typeof (r as Promise<unknown>).catch === "function") (r as Promise<unknown>).catch(() => undefined);
      } catch {
        /* the next busy answer schedules again */
      }
    }, wait);
  }

  reset(): void {
    this.n = 0;
    this.cancel();
  }

  cancel(): void {
    clearPoll(this.timer);
    this.timer = null;
  }
}
