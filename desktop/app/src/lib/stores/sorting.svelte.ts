// cg155 — Calls › To sort and Filed: the calls recorded with no project ("Decide later"), for the
// whole Mac, and the clicks that file them into projects. Nothing is ever filed without a click:
// a suggestion is only shown, and "File it" is the person's choice. Unfile and Delete go through
// `!` routes, so the shell asks first in a native dialog; Cancel there changes nothing.
//
// Busy engine (cg151): a list already on screen stays with a quiet note; an empty screen shows the
// calm waiting state; the store asks again by itself. No red panel for busy.

import { bus, EVENTS } from "../bus";
import { refreshOn, VISIBLE_MS } from "../quiet";
import { clearPoll, pollInterval } from "../visibleTimer";
import { failureOf, NOTE_STILL, QuietRetry } from "../calm";
import { callsApi, fileResultText, splitSorting, toSortCount, type TranscribeJob } from "../calls";
import { errorMessage, isCancelled } from "../errors";

type Load = "idle" | "loading" | "loaded" | "error";

/** What the last click did, shown under that call (and kept until the next click on it). */
export interface SortOutcome { jobId: string; text: string; ok: boolean }

export class SortingStore {
  rows = $state<TranscribeJob[]>([]);
  status = $state<Load>("idle");
  /** busy and nothing to show yet: the calm waiting state */
  waiting = $state(false);
  /** busy with a list on screen: one quiet line */
  note = $state<string | null>(null);
  error = $state<string | null>(null);
  /** the call a click is working on */
  busyId = $state<string | null>(null);
  outcome = $state<SortOutcome | null>(null);
  private started = false;
  private timer: ReturnType<typeof setInterval> | null = null;
  private calm = new QuietRetry(() => this.load());
  /** s2: an older reply never lands over a newer one */
  private seq = 0;

  get toSort(): TranscribeJob[] {
    return splitSorting(this.rows).toSort;
  }
  get filed(): TranscribeJob[] {
    return splitSorting(this.rows).filed;
  }
  /** the rail's count */
  get count(): number {
    return toSortCount(this.rows);
  }

  /** Once: load, then look again every 30 s (and whenever documents change). */
  start(everyMs = 30_000) {
    if (this.started) return;
    this.started = true;
    void this.load();
    this.timer = pollInterval(() => void this.load(), everyMs);
    // s8: folded like every other store (a burst of changes, one import tick a second, is one read; the last one still runs)
    bus.on(EVENTS.DOCUMENTS_CHANGED, (d) => refreshOn("sorting", () => this.load(), VISIBLE_MS, d));
  }

  stop() {
    clearPoll(this.timer);
    this.timer = null;
    this.calm.cancel();
    this.started = false;
  }

  async load() {
    const my = ++this.seq;
    if (this.status === "idle") this.status = "loading";
    try {
      const r = await callsApi.jobs();
      if (my !== this.seq) return;
      this.rows = r.jobs ?? [];
      this.status = "loaded";
      this.waiting = false;
      this.note = null;
      this.error = null;
      this.calm.reset();
    } catch (e) {
      if (my !== this.seq) return;
      const how = failureOf(e, this.status === "loaded");
      if (how === "keep") {
        this.note = NOTE_STILL;
        this.calm.schedule();
      } else if (how === "wait") {
        this.status = "loading";
        this.waiting = true;
        this.error = null;
        this.calm.schedule();
      } else {
        this.status = "error";
        this.error = errorMessage(e);
        this.waiting = false;
      }
    }
  }

  private put(job: TranscribeJob | undefined) {
    if (!job) return;
    const i = this.rows.findIndex((r) => r.id === job.id);
    this.rows = i >= 0 ? this.rows.map((r) => (r.id === job.id ? job : r)) : [job, ...this.rows];
  }

  private async act(id: string, fn: () => Promise<void>) {
    if (this.busyId) return;
    this.busyId = id;
    this.outcome = null;
    try {
      await fn();
    } catch (e) {
      // Cancel in the shell's dialog: nothing happened, nothing to say
      if (!isCancelled(e)) this.outcome = { jobId: id, text: errorMessage(e), ok: false };
    } finally {
      this.busyId = null;
    }
  }

  /** File a call into one or more projects. Each project answers for itself. */
  file(id: string, projects: string[]) {
    return this.act(id, async () => {
      const names = [...new Set(projects.map((p) => p.trim()).filter(Boolean))];
      if (!names.length) return;
      const r = await callsApi.fileJob(id, names);
      this.put(r.job);
      this.outcome = { jobId: id, text: fileResultText(r.results ?? []), ok: (r.results ?? []).every((x) => x.ok) };
      bus.emit(EVENTS.DOCUMENTS_CHANGED);
    });
  }

  /** Take a call out of one project (the shell asks first). */
  unfile(id: string, project: string) {
    return this.act(id, async () => {
      const r = await callsApi.unfileJob(id, project);
      this.put(r.job);
      this.outcome = {
        jobId: id, ok: true,
        text: r.job?.state === "to_sort" ? `Removed from ${project}. It is back in To sort.` : `Removed from ${project}.`,
      };
      bus.emit(EVENTS.DOCUMENTS_CHANGED);
    });
  }

  /** Move: file into the new project, then take it out of the old one (the shell asks for that). */
  move(id: string, from: string, to: string) {
    return this.act(id, async () => {
      const r = await callsApi.fileJob(id, [to]);
      this.put(r.job);
      const res = (r.results ?? []).find((x) => x.project === to);
      if (!res?.ok) {
        this.outcome = { jobId: id, text: `${fileResultText(r.results ?? [])} It is still in ${from}.`, ok: false };
        return;
      }
      bus.emit(EVENTS.DOCUMENTS_CHANGED);
      try {
        const u = await callsApi.unfileJob(id, from);
        this.put(u.job);
        this.outcome = { jobId: id, text: `Moved from ${from} to ${to}.`, ok: true };
      } catch (e) {
        this.outcome = isCancelled(e)
          ? { jobId: id, text: `Filed in ${to}. It is still in ${from} too.`, ok: true }
          : { jobId: id, text: `Filed in ${to}, but it could not be taken out of ${from}: ${errorMessage(e)}`, ok: false };
      }
      bus.emit(EVENTS.DOCUMENTS_CHANGED);
    });
  }

  /** Delete a call that waits to be sorted (the shell asks first). */
  discard(id: string) {
    return this.act(id, async () => {
      const r = await callsApi.discardJob(id);
      if (r.discarded) this.rows = this.rows.filter((x) => x.id !== id);
    });
  }

  /** Work the suggestion out again (projects may have changed since it was transcribed). */
  suggest(id: string) {
    return this.act(id, async () => {
      const r = await callsApi.suggestJob(id);
      this.put(r.job);
    });
  }
}

export const sorting = new SortingStore();
