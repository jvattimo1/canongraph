// s3a: one shared way to run a poll that rests while the window is hidden (minimised, on another
// desktop, behind a full-screen window) and comes back at once when it is shown again.
//
// A timer made here fires as usual while the window is visible. If it fires while the window is
// hidden, its work is NOT run: it waits, and runs once, immediately, when the window becomes visible.
// A chain that re-schedules itself from inside its callback (a poll that asks, then sets the next
// timer) therefore simply pauses, and resumes with one refresh. Nothing is skipped silently: the page
// shows nothing while hidden, and the first thing it does on return is ask.
//
// Not for: the recording status (it must keep running for the recording), one-shot UI timers
// (a "copied" label), local-only clocks, and timers that are not polls.

type Id = ReturnType<typeof setTimeout>;

const waiting = new Map<Id, () => void>();
let wired = false;

/** hidden = minimised or fully covered. A page still "prerender"ing, or any non-browser host, is not hidden. */
export function isHidden(): boolean {
  return typeof document !== "undefined" && document.visibilityState === "hidden";
}

function wire() {
  if (wired || typeof document === "undefined") return;
  wired = true;
  document.addEventListener("visibilitychange", resume);
  // A missed "visible" event must never leave every poll parked for good: the window gaining focus or
  // being shown again resumes too, and a slow check (RECHECK_MS) catches whatever none of them reported.
  if (typeof window !== "undefined") {
    window.addEventListener("focus", resume);
    window.addEventListener("pageshow", resume);
  }
}

let recheck: Id | null = null;

function resume() {
  if (isHidden()) return;
  if (recheck) { clearInterval(recheck); recheck = null; }
  const due = [...waiting.values()];
  waiting.clear();
  for (const fn of due) fn();
}

function park(id: Id, fn: () => void) {
  waiting.set(id, fn);
  if (!recheck) recheck = setInterval(resume, RECHECK_MS);
}

/** how often parked polls are re-checked against the window's state, in case no event said it is shown */
export const RECHECK_MS = 30000;

/** Like setTimeout, for a poll. Cancel with clearPoll(). */
export function pollTimeout(fn: () => void, ms: number): Id {
  wire();
  const id: Id = setTimeout(() => {
    if (isHidden()) park(id, fn);
    else fn();
  }, ms);
  return id;
}

/** Like setInterval, for a poll: ticks that fall while hidden collapse into one run on return. Cancel with clearPoll(). */
export function pollInterval(fn: () => void, ms: number): Id {
  wire();
  const id: Id = setInterval(() => {
    if (isHidden()) park(id, fn);
    else fn();
  }, ms);
  return id;
}

/** Cancel a timer from pollTimeout / pollInterval (also one that is waiting for the window to show). */
export function clearPoll(id: Id | null | undefined): void {
  if (id == null) return;
  clearTimeout(id);
  clearInterval(id);
  waiting.delete(id);
}
