// cg34 — a decision burst must not fan out into a refetch storm.
//
// Every accept / reject emits PROPOSALS_CHANGED (and an accept GRAPH_CHANGED); the stores that
// listen used to refetch AT ONCE, once per decision: the graph view, the Library, the memory rail,
// the pending count, the subject prompt and the conflicts index. Each of those is a whole-memory
// read the engine must REBUILD after the write that caused it, so on a real-sized memory a person
// clicking Accept every half second queued dozens of them behind the next click — the click took
// 6 s (p95 18 s), a batch of 50 took 40 s (docs/cg2/DECISION_SPEED.md).
//
// `quiet(key, fn, ms)` is a TRAILING debounce per key: calls inside the window fold into ONE run,
// `ms` after the LAST call, and a steady stream still runs at least every `MAX_WAIT` (a reviewer
// who never pauses still sees the counts move). A screen that is not open uses a long window
// (HIDDEN_MS: nobody is looking, it refreshes on the next visit anyway); an open one a short one
// (VISIBLE_MS).
export const VISIBLE_MS = 1500;
export const HIDDEN_MS = 8000;
export const MAX_WAIT = 20000;

// cg151 — while an import runs, the engine is slow and every change event used to start another
// whole-project refetch. So: a key runs at most once every IMPORT_GAP_MS (30 s) while the probe says
// an import is running, never while its previous run is still in flight, and the importer calls
// `flushQuiet()` once when it finishes (the one final fetch).
export const IMPORT_GAP_MS = 30000;
let importing: () => boolean = () => false;
/** The importer registers how to tell that an import is running. */
export function setImportProbe(fn: () => boolean): void {
  importing = fn;
}
const lastRun = new Map<string, number>();
const inFlight = new Set<string>();

/** Run `fn` for `key`, tracking its start time and whether it is still in flight. */
function runKey(key: string, fn: () => unknown): void {
  lastRun.set(key, Date.now());
  try {
    const r = fn();
    if (r && typeof (r as Promise<unknown>).then === "function") {
      inFlight.add(key);
      (r as Promise<unknown>).then(
        () => inFlight.delete(key),
        () => inFlight.delete(key),
      );
    }
  } catch {
    /* a refresh that fails is retried by the next change */
  }
}

interface Slot {
  timer: ReturnType<typeof setTimeout>;
  first: number;
  fn: () => unknown;
}
const slots = new Map<string, Slot>();

/** Fold calls for `key` into one `fn()` run `ms` after the last of them (never later than
 * MAX_WAIT after the first). Returns nothing: callers must not await a refresh they deferred. */
export function quiet(key: string, fn: () => unknown, ms: number = VISIBLE_MS): void {
  const now = Date.now();
  const prev = slots.get(key);
  if (prev) clearTimeout(prev.timer);
  const first = prev?.first ?? now;
  let wait = Math.max(0, Math.min(ms, first + MAX_WAIT - now));
  if (importing()) wait = Math.max(wait, (lastRun.get(key) ?? 0) + IMPORT_GAP_MS - now);
  const timer = setTimeout(() => {
    slots.delete(key);
    if (inFlight.has(key)) {
      // the last run has not answered yet: do not start a second one beside it
      quiet(key, fn, 2000);
      return;
    }
    runKey(key, fn);
  }, wait);
  slots.set(key, { timer, first, fn });
}

/** What a bus handler uses to refetch: folded like `quiet`, EXCEPT when the event carries a
 * `reason` (a change the person just made by hand — a fiscal year, a source ranking): that one
 * runs at once and returns its promise, so `await Promise.all(bus.emit(...))` still waits for
 * the new data. Any run already waiting for the same key is dropped (this one is newer). */
export function refreshOn(key: string, fn: () => unknown, ms: number, detail?: unknown): unknown {
  if (detail && typeof detail === "object" && "reason" in detail) {
    const prev = slots.get(key);
    if (prev) {
      clearTimeout(prev.timer);
      slots.delete(key);
    }
    return fn();
  }
  quiet(key, fn, ms);
  return undefined;
}

/** The window for a screen: short when it is the one open, long when it is not. */
export function windowFor(open: boolean): number {
  return open ? VISIBLE_MS : HIDDEN_MS;
}

/** Run every deferred refresh now (a screen was just opened; tests). */
export function flushQuiet(key?: string): void {
  for (const [k, s] of [...slots]) {
    if (key && k !== key) continue;
    clearTimeout(s.timer);
    slots.delete(k);
    if (inFlight.has(k)) {
      quiet(k, s.fn, 1000);
      continue;
    }
    runKey(k, s.fn);
  }
}

export function pendingQuiet(): string[] {
  return [...slots.keys()];
}
