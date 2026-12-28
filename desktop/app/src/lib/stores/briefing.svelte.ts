// cg160 — the Briefing's store. Reads the engine's saved briefing; nothing moves while the person
// reads: a newer briefing with more lines waits behind "3 new lines (show)". Busy engine (cg151): a
// briefing on screen stays with a quiet note; an empty screen shows the calm waiting state.

import { call } from "../api";
import { clearPoll, pollInterval } from "../visibleTimer";
import { bus, EVENTS } from "../bus";
import { failureOf, isUpdating, NOTE_STILL, QuietRetry } from "../calm";
import { errorMessage } from "../errors";
import { visibleBriefing, clockText, foldCaughtUp, laterUntil, newLineCount, pendingCount, settleRequest, settledText, weekdayText, withoutLine, type Briefing, type DisagreeLine } from "../briefing";
import { ui } from "./ui.svelte";

type Load = "idle" | "loading" | "loaded" | "error";

/** how long Undo stays after "I'm caught up" or a Settle */
export const UNDO_MS = 8000;
/** How long "Saved: … Undo" stays after a Settle: long enough to read the answer and the reason. */
export const SETTLED_MS = 20000;
/** how often the page looks for a newer saved briefing while an import runs */
export const POLL_MS = 15000;

export const briefingApi = {
  get: () => call<Briefing>("/api/v1/briefing"),
  caughtUp: (as_of: string) => call<{ marker: string; undo_token: string }>("/api/v1/briefing/caught-up", { as_of }),
  undoCaughtUp: (undo_token: string) => call<{ marker: string | null }>("/api/v1/briefing/caught-up/undo", { undo_token }),
  later: (line_id: string) => call<{ line_id: string; back_at: string }>("/api/v1/briefing/later", { line_id }),
  clientQuestion: (line_id: string) => call<{ line_id: string; count: number }>("/api/v1/briefing/client-questions", { line_id }),
  settle: (req: ReturnType<typeof settleRequest>) => call<{ batch_id: string; resolved: number }>("/api/v1/conflicts/check", req),
  undoSettle: (batch_id: string) => call<{ undone: number }>("/api/v1/conflicts/undo_batch", { batch_id }),
};

export class BriefingStore {
  /** what the page shows */
  shown = $state<Briefing | null>(null);
  /** a newer saved briefing, held back while the person reads */
  next = $state<Briefing | null>(null);
  status = $state<Load>("idle");
  waiting = $state(false);
  note = $state<string | null>(null);
  error = $state<string | null>(null);
  /** after "I'm caught up": the Undo shown for a few seconds */
  undo = $state<{ token: string; before: Briefing } | null>(null);
  /** after a Settle: the line's question and its Undo */
  settledUndo = $state<{ batch: string; question: string; saved: string; before: Briefing } | null>(null);
  earlierOpen = $state(false);
  busyId = $state<string | null>(null);
  private retry = new QuietRetry(() => this.load());
  private poll: ReturnType<typeof setInterval> | null = null;
  private undoTimer: ReturnType<typeof setTimeout> | null = null;
  private settleTimer: ReturnType<typeof setTimeout> | null = null;
  private wired = false;
  /** s2: the poll and the retry run while any viewer (the Briefing screen, the rail, the Overview) is mounted */
  private onScreen = true;
  private viewers = new Set<string>();
  /** s2: bumped by every read and every project switch; an older reply is dropped */
  private seq = 0;

  get count(): number {
    return newLineCount(visibleBriefing(this.shown));
  }
  get pending(): number {
    return pendingCount(this.shown, this.next);
  }

  /** A viewer asks for the briefing to be kept fresh. Each viewer names itself, so a repeat call from the
   * same one counts once; the poll runs until the last viewer calls stop() or the project changes. */
  start(viewer = "screen") {
    const wasAway = !this.onScreen;
    this.viewers.add(viewer);
    this.onScreen = true;
    if (this.wired) {
      if (wasAway) void this.load(); // a poll or retry that was stopped starts again from the next read
      return;
    }
    this.wired = true;
    bus.on(EVENTS.MEMORY_SWITCHED, () => {
      this.seq++;
      this.stopPoll();
      this.shown = null;
      this.next = null;
      this.earlierOpen = false;
      return this.load();
    });
    bus.on(EVENTS.IMPORT_FINISHED, () => this.load());
    void this.load();
  }

  /** Reads the saved briefing. The first read (or one where nothing new would move) is shown at
   * once; a later read that adds lines waits behind the bar. */
  /** s2: the screen was left: no poll, no retry (a read in flight still lands but starts nothing) */
  stop(viewer = "screen") {
    this.viewers.delete(viewer);
    if (this.viewers.size > 0) return;
    this.onScreen = false;
    this.stopPoll();
    this.retry.cancel();
  }

  private stopPoll() {
    clearPoll(this.poll);
    this.poll = null;
  }

  async load() {
    const my = ++this.seq;
    this.status = this.shown ? "loaded" : "loading";
    try {
      const got = await briefingApi.get();
      if (my !== this.seq) return;
      const b = visibleBriefing(got);
      this.error = null;
      this.waiting = false;
      this.retry.reset();
      if (!this.shown || this.shown.header.state !== "ready" || pendingCount(this.shown, b) === 0) {
        this.shown = b;
        this.next = null;
      } else {
        this.next = b;
      }
      this.note = isUpdating(b) ? `Showing the briefing saved at ${clockText(b.header.as_of)} — CanonGraph is working through your files` : null;
      this.status = "loaded";
      this.schedulePoll(b);
    } catch (e) {
      if (my !== this.seq) return;
      const how = failureOf(e, !!this.shown);
      if (how === "keep") {
        this.note = this.shown ? `Showing the briefing saved at ${clockText(this.shown.header.as_of)} — ${NOTE_STILL.replace(/^Still updating — /, "")}` : NOTE_STILL;
        if (this.onScreen) this.retry.schedule();
      } else if (how === "wait") {
        this.waiting = true;
        if (this.onScreen) this.retry.schedule();
      } else {
        this.status = "error";
        this.error = errorMessage(e);
      }
    }
  }

  private schedulePoll(b: Briefing) {
    const live = !!b.working || b.header.state === "preparing" || !!b.updating;
    if (!this.onScreen) return this.stopPoll();
    if (live && !this.poll) this.poll = pollInterval(() => void this.load(), POLL_MS);
    if (!live && this.poll) {
      clearPoll(this.poll);
      this.poll = null;
    }
  }

  retryNow() {
    this.retry.cancel();
    return this.load();
  }

  /** the "3 new lines (show)" bar */
  showPending() {
    if (this.next) this.shown = this.next;
    this.next = null;
  }

  async caughtUp() {
    const b = this.shown;
    if (!b) return;
    this.busyId = "caught-up";
    this.shown = foldCaughtUp(b, new Date());
    this.earlierOpen = false;
    try {
      const r = await briefingApi.caughtUp(b.header.as_of);
      this.undo = { token: r.undo_token, before: b };
      if (this.undoTimer) clearTimeout(this.undoTimer);
      this.undoTimer = setTimeout(() => (this.undo = null), UNDO_MS);
    } catch (e) {
      this.shown = b;
      ui.toast("danger", "Could not mark the briefing as read", errorMessage(e));
    } finally {
      this.busyId = null;
    }
  }

  async undoCaughtUp() {
    const u = this.undo;
    if (!u) return;
    this.undo = null;
    this.shown = u.before;
    try {
      await briefingApi.undoCaughtUp(u.token);
    } catch (e) {
      ui.toast("danger", "Could not undo", errorMessage(e));
    }
  }

  async later(id: string) {
    const b = this.shown;
    if (!b) return;
    this.shown = withoutLine(b, id);
    try {
      const r = await briefingApi.later(id);
      ui.toast("ok", "Hidden for three days", `It comes back on ${weekdayText(r.back_at || laterUntil(new Date()))}.`);
    } catch (e) {
      this.shown = b;
      ui.toast("danger", "Could not hide that line", errorMessage(e));
    }
  }

  async clientQuestion(id: string) {
    try {
      const r = await briefingApi.clientQuestion(id);
      ui.toast("ok", "Added to client questions", `${r.count} on the list for this project.`);
    } catch (e) {
      ui.toast("danger", "Could not add it", errorMessage(e));
    }
  }

  /** Settle = the same record as resolving in Findings (the conflicts check), undoable. */
  async settle(l: DisagreeLine, answer: "a" | "b" | "both", reason?: string): Promise<boolean> {
    const b = this.shown;
    if (!b) return false;
    this.busyId = l.id;
    try {
      const r = await briefingApi.settle(settleRequest(l, answer, reason));
      this.shown = withoutLine(b, l.id);
      this.settledUndo = { batch: r.batch_id, question: l.question, saved: settledText(l, answer, reason), before: b };
      if (this.settleTimer) clearTimeout(this.settleTimer);
      this.settleTimer = setTimeout(() => (this.settledUndo = null), SETTLED_MS);
      bus.emit(EVENTS.GRAPH_CHANGED);
      return true;
    } catch (e) {
      ui.toast("danger", "Could not record that", errorMessage(e));
      return false;
    } finally {
      this.busyId = null;
    }
  }

  async undoSettle() {
    const u = this.settledUndo;
    if (!u) return;
    this.settledUndo = null;
    this.shown = u.before;
    try {
      await briefingApi.undoSettle(u.batch);
    } catch (e) {
      ui.toast("danger", "Could not undo", errorMessage(e));
    }
  }
}

export const briefingStore = new BriefingStore();
