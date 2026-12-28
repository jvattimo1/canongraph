// cg31 — retries that back off. A request the engine could not answer in time (or answered
// `engine_busy`) is NOT re-fired at once: the next try waits 5 s, then 10, 20, 40, then every 60 s.
// Re-firing a 60-second request immediately is what kept a busy engine busy.

import { clearPoll, pollTimeout } from "./visibleTimer";

/** PURE. The wait before retry number `failures` (1-based), in milliseconds. */
export function retryDelay(failures: number, baseMs = 5000, maxMs = 60000): number {
  if (failures <= 0) return 0;
  return Math.min(maxMs, baseMs * 2 ** (failures - 1));
}

/** One in-flight load at a time, with a backed-off retry after a failure. `run` resolves true on
 * success. While a load runs, further requests are folded into ONE reload after it. */
export class SingleFlight {
  private running = false;
  private again = false;
  private failures = 0;
  private timer: ReturnType<typeof setTimeout> | null = null;
  /** resolved when the run that will serve the request ends (success or failure) */
  private current: (() => void)[] = [];
  private next: (() => void)[] = [];
  constructor(private run: () => Promise<boolean>, private delay = retryDelay) {}

  /** `force`: a person asked (a click), so a waiting retry is replaced by an immediate try.
   * Resolves when the attempt that serves this request has finished. */
  request(force = false): Promise<void> {
    return new Promise<void>((resolve) => {
      if (this.running) {
        this.again = true;
        this.next.push(resolve);
        return;
      }
      if (this.timer && !force) {
        this.next.push(resolve); // a backed-off retry is already scheduled
        return;
      }
      clearPoll(this.timer);
      this.timer = null;
      this.next.push(resolve);
      void this.go();
    });
  }

  get waitingRetry(): boolean {
    return this.timer != null;
  }

  private async go() {
    this.running = true;
    this.current = this.next;
    this.next = [];
    let ok = false;
    try {
      ok = await this.run();
    } catch {
      ok = false;
    }
    this.running = false;
    const done = this.current;
    this.current = [];
    for (const r of done) r();
    if (ok) {
      this.failures = 0;
      if (this.again) {
        this.again = false;
        void this.go();
      }
      return;
    }
    this.failures++;
    this.again = false;
    this.timer = pollTimeout(() => {
      this.timer = null;
      void this.go();
    }, this.delay(this.failures));
  }
}
