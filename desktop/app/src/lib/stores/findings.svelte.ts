// cg321 — the Findings list: read from the engine, filtered here, marked with one write each. A mark shows at once
// (the item moves) and the engine's own read follows; a failed mark puts the item back and says so.

import { bus, EVENTS } from "../bus";
import { isUpdating, QuietRetry } from "../calm";
import { errorMessage } from "../errors";
import { findingsApi, withState, type Filters, type Finding, type FindingState, type FindingsView, NO_FILTER } from "../findings";

/** how soon a list the engine is still bringing up to date is asked for again */
export const FINDINGS_POLL_MS = 5000;

class FindingsStore {
  view = $state<FindingsView | null>(null);
  status = $state<"idle" | "loading" | "loaded" | "error">("idle");
  filters = $state<Filters>({ ...NO_FILTER });
  error = $state<string | null>(null);
  busy = $state<string[]>([]);
  /** s2: bumped on a project switch; a reply that began before it is dropped */
  private seq = 0;
  /** the newest read (or mark): an older read that lands later is dropped */
  private turn = 0;
  private onScreen = true;
  private again = new QuietRetry(() => this.read());

  get updating(): boolean {
    return isUpdating(this.view);
  }

  /** the screen was left: nothing more is asked until it is opened again */
  stop(): void {
    this.onScreen = false;
    this.again.cancel();
  }

  /** a project switch: nothing of the old project stays on screen or can be marked against the new one */
  reset(): void {
    this.seq++;
    this.again.reset();
    this.view = null;
    this.status = "idle";
    this.error = null;
    this.busy = [];
  }

  get items(): Finding[] {
    return this.view?.items ?? [];
  }

  /** the screen was opened (or "Try again") */
  load(): Promise<void> {
    this.onScreen = true;
    return this.read();
  }

  private async read(): Promise<void> {
    if (this.status === "loading") return;
    if (this.status !== "loaded") this.status = "loading";
    const my = this.seq;
    const turn = ++this.turn;
    try {
      const v = await findingsApi.get();
      if (my !== this.seq || turn !== this.turn) return;
      if (v && Array.isArray(v.items)) {
        this.view = v;
        this.status = "loaded";
        this.error = null;
        if (!isUpdating(v)) this.again.reset();
        else if (this.onScreen) this.again.schedule(FINDINGS_POLL_MS);
      }
    } catch (e) {
      if (my !== this.seq || turn !== this.turn) return;
      // keep what is shown; say so only when there is nothing to show
      if (!this.view) this.status = "error";
      this.error = errorMessage(e);
      if (this.onScreen && this.updating) this.again.schedule();
    }
  }

  setFilter(patch: Partial<Filters>): void {
    this.filters = { ...this.filters, ...patch };
  }

  async mark(id: string, state: FindingState): Promise<boolean> {
    const before = this.view;
    if (!before || this.busy.includes(id)) return false;
    const my = this.seq;
    this.turn++;
    this.busy = [...this.busy, id];
    this.view = { ...before, items: withState(before.items, id, state) };
    try {
      await findingsApi.mark(id, state);
      if (my !== this.seq) return true; // the project changed meanwhile: the mark was made where it was meant
      this.error = null;
      await this.read(); // not load(): the screen may have been left meanwhile
      return true;
    } catch (e) {
      if (my !== this.seq) return false;
      this.view = before;
      this.error = errorMessage(e);
      if (this.onScreen && this.updating) this.again.schedule(FINDINGS_POLL_MS); // the read this mark overtook was dropped
      return false;
    } finally {
      if (my === this.seq) this.busy = this.busy.filter((x) => x !== id);
    }
  }
}

export const findingsStore = new FindingsStore();
bus.on(EVENTS.MEMORY_SWITCHED, () => findingsStore.reset());
