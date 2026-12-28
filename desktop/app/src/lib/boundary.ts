// s2: "Try again" on a screen or block that failed to draw. Resetting the boundary alone re-draws the
// same store state and so fails the same way; the retry first asks the screen's store to read again.
// If the same screen fails again straight away, the retry is not offered again (no loop): the person
// is told it still cannot be drawn, with the error line.
import type { Screen } from "./stores/ui.svelte";
import { overviewStore } from "./stores/overview.svelte";
import { findingsStore } from "./stores/findings.svelte";
import { briefingStore } from "./stores/briefing.svelte";
import { autopilotStore } from "./stores/autopilot.svelte";
import { projectMap } from "./stores/projectmap.svelte";
import { library } from "./stores/library.svelte";
import { callsStore } from "./stores/calls.svelte";
import { templatesStore } from "./stores/templates.svelte";
import { graph } from "./stores/graph.svelte";
import { conflictsStore } from "./stores/conflicts.svelte";
import { schemaStore } from "./stores/schema.svelte";

/** A retry that fails again within this long of the retry is "still cannot be drawn". */
export const RETRY_WINDOW_MS = 10_000;

/** What reading a screen's data again means, per screen. Screens without a store of their own have none. */
export const SCREEN_RELOAD: Partial<Record<Screen, () => unknown>> = {
  overview: () => overviewStore.load(),
  findings: () => findingsStore.load(),
  briefing: () => briefingStore.load(),
  activity: () => autopilotStore.load(true),
  projects: () => projectMap.load(),
  library: () => library.load(),
  calls: () => callsStore.load(),
  templates: () => templatesStore.load(),
  graph: () => graph.load(true),
  conflicts: () => conflictsStore.load(),
  schema: () => schemaStore.load(true),
};

/** Read the screen's data again. Never throws: a failed read is the store's own error state. */
export async function reloadScreen(screen: Screen): Promise<void> {
  try {
    await SCREEN_RELOAD[screen]?.();
  } catch {
    /* the store shows its own error; the retry still re-draws */
  }
}

/** Remembers when a retry was last made, so a failure right after it is not retried again. */
export class RetryGate {
  private at: number | null = null;
  constructor(private windowMs = RETRY_WINDOW_MS) {}
  /** The person pressed "Try again". */
  retried(now = Date.now()) {
    this.at = now;
  }
  /** How long until a retry is offered again (0 when none was made or the window has passed). */
  remaining(now = Date.now()): number {
    return this.at === null ? 0 : Math.max(0, this.windowMs - (now - this.at));
  }
  /** Is a failure seen now the same failure coming straight back? */
  recurred(now = Date.now()): boolean {
    return this.at !== null && now - this.at < this.windowMs;
  }
}

/** "Try again": read the data again, note the retry, then draw again (in that order). */
export async function retryDraw(gate: RetryGate, reload: (() => unknown) | undefined, reset: () => void): Promise<void> {
  try {
    await reload?.();
  } catch {
    /* the store shows its own error; the retry still re-draws */
  }
  gate.retried();
  reset();
}
