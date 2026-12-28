// The tutorial's state: the tour (where it is, whether it is running), the getting-started
// checklist, first-visit tips, the Help menu, and the sample memory. Progress persists per install
// in localStorage (the engine has no per-install UI-state store; every access is try/caught and a
// storage failure only means the tutorial may show again).

import { BEATS, CHECKLIST, STEPS, TIPS, stepOf, type Beat } from "./steps";
import { onSignal, type Signal } from "./signals";

const KEY = "cg.tutorial.v1";

export interface Persisted {
  /** index into BEATS of the current beat; null = no tour in progress */
  beat: number | null;
  /** the tour was finished (or skipped) at least once */
  toured: boolean;
  /** checklist ids done */
  done: Record<string, boolean>;
  /** the checklist retired itself (all done) or was dismissed */
  checklistRetired: boolean;
  /** tips already shown and dismissed */
  tipsSeen: Record<string, boolean>;
  /** sample memories this install created (the only ones "Delete sample" will ever delete) */
  samples: string[];
  /** the memory to return to when a sample is deleted */
  returnTo: string | null;
}

const EMPTY: Persisted = { beat: null, toured: false, done: {}, checklistRetired: false, tipsSeen: {}, samples: [], returnTo: null };

/** PURE. Parse stored progress, tolerating anything. */
export function parsePersisted(raw: string | null): Persisted {
  try {
    const v = JSON.parse(raw || "{}") as Partial<Persisted>;
    const obj = (x: unknown) => (x && typeof x === "object" && !Array.isArray(x) ? (x as Record<string, boolean>) : {});
    return {
      beat: typeof v.beat === "number" && v.beat >= 0 && v.beat < BEATS.length ? v.beat : null,
      toured: !!v.toured,
      done: obj(v.done),
      checklistRetired: !!v.checklistRetired,
      tipsSeen: obj(v.tipsSeen),
      samples: Array.isArray(v.samples) ? v.samples.filter((s) => typeof s === "string") : [],
      returnTo: typeof v.returnTo === "string" ? v.returnTo : null,
    };
  } catch {
    return { ...EMPTY };
  }
}

/** PURE. A signal against the checklist: the ids it ticks. */
export function ticks(s: Signal): string[] {
  return CHECKLIST.filter((c) => c.on.includes(s)).map((c) => c.id);
}

/** PURE. Does this signal complete this beat? */
export function completes(beat: Beat, s: Signal): boolean {
  return beat.on.includes(s);
}

class TutorialStore {
  p = $state<Persisted>({ ...EMPTY });
  /** the tour overlay is showing (it can be paused without losing its place) */
  running = $state(false);
  helpOpen = $state(false);
  checklistOpen = $state(false);
  /** a tip currently on screen */
  tip = $state<string | null>(null);
  /** a beat just completed — a short "done" flash before the next one */
  flash = $state<string | null>(null);
  private loaded = false;
  private flashTimer: ReturnType<typeof setTimeout> | null = null;

  load() {
    if (this.loaded) return;
    this.loaded = true;
    try {
      this.p = parsePersisted(localStorage.getItem(KEY));
    } catch {
      this.p = { ...EMPTY };
    }
    onSignal((s) => this.onSignal(s));
  }

  private save() {
    try {
      localStorage.setItem(KEY, JSON.stringify(this.p));
    } catch {
      /* progress only */
    }
  }

  private set(patch: Partial<Persisted>) {
    this.p = { ...this.p, ...patch };
    this.save();
  }

  // ---- the tour ----

  get beat(): Beat | null {
    return this.p.beat == null ? null : BEATS[this.p.beat];
  }

  get beatIndex(): number {
    return this.p.beat ?? 0;
  }

  get step() {
    return stepOf(this.beatIndex);
  }

  get total() {
    return STEPS.length;
  }

  /** a tour was started and not finished — the Help menu offers "Resume" */
  get resumable(): boolean {
    return this.p.beat != null && !this.running;
  }

  start(from = 0) {
    this.set({ beat: from });
    this.running = true;
    this.helpOpen = false;
    this.checklistOpen = false;
  }

  resume() {
    if (this.p.beat == null) return this.start(0);
    this.running = true;
    this.helpOpen = false;
  }

  /** pause: the overlay goes away, the place is kept */
  pause() {
    this.running = false;
  }

  /** skip the whole tour (it can be replayed from Help) */
  skip() {
    this.running = false;
    this.set({ beat: null, toured: true });
  }

  /** move on — only ever called for a real completion, or an explicit fallback button */
  advance() {
    if (this.p.beat == null) return;
    const next = this.p.beat + 1;
    if (next >= BEATS.length) {
      this.running = false;
      this.set({ beat: null, toured: true });
      this.flashDone("tour", 3600);
      return;
    }
    this.set({ beat: next });
  }

  private flashDone(id: string, ms = 1400) {
    this.flash = id;
    if (this.flashTimer) clearTimeout(this.flashTimer);
    this.flashTimer = setTimeout(() => (this.flash = null), ms);
  }

  private onSignal(s: Signal) {
    // the checklist ticks from real actions, tour or no tour
    const ids = ticks(s).filter((id) => !this.p.done[id]);
    if (ids.length) {
      const done = { ...this.p.done };
      for (const id of ids) done[id] = true;
      this.set({ done });
    }
    // the tour advances only while it is running and only on the beat's own signal
    const b = this.beat;
    if (this.running && b && completes(b, s)) {
      this.flashDone(b.id);
      this.advance();
    }
  }

  // ---- checklist ----

  get checklist() {
    return CHECKLIST.map((c) => ({ ...c, done: !!this.p.done[c.id] }));
  }

  get checklistDone(): number {
    return CHECKLIST.filter((c) => this.p.done[c.id]).length;
  }

  get showChecklist(): boolean {
    return !this.p.checklistRetired;
  }

  retireChecklist() {
    this.checklistOpen = false;
    this.set({ checklistRetired: true });
  }

  /** mark a checklist item from state that already exists (a memory that already has documents) */
  markDone(id: string) {
    if (this.p.done[id]) return;
    this.set({ done: { ...this.p.done, [id]: true } });
  }

  // ---- tips ----

  maybeTip(id: string) {
    if (!(id in TIPS) || this.p.tipsSeen[id] || this.tip || this.running) return;
    this.tip = id;
  }

  dismissTip() {
    if (!this.tip) return;
    this.set({ tipsSeen: { ...this.p.tipsSeen, [this.tip]: true } });
    this.tip = null;
  }

  resetTips() {
    this.set({ tipsSeen: {} });
    this.helpOpen = false;
  }

  // ---- sample memories ----

  rememberSample(name: string, returnTo: string | null) {
    this.set({ samples: [...new Set([...this.p.samples, name])], returnTo: returnTo && returnTo !== name ? returnTo : this.p.returnTo });
  }

  forgetSample(name: string) {
    this.set({ samples: this.p.samples.filter((s) => s !== name) });
  }

  isSample(name: string | null): boolean {
    return !!name && this.p.samples.includes(name);
  }
}

export const tutorial = new TutorialStore();
