// cg26 — the memory's subject: GET /v1/subject, Undo, and removing weak links. The engine picks the
// subject itself when it is clear; the Graph panel shows the confirmed line and the weak-link legend.

import { subjectApi } from "../api";
import { clearPoll, pollTimeout } from "../visibleTimer";
import { bus, EVENTS } from "../bus";
import { quiet, refreshOn, windowFor } from "../quiet";
import { busyDelayMs, errorMessage, isAdminForbidden, isEngineBusy, parseCallError } from "../errors";
import type { SubjectView } from "../types";
import { memory } from "./memory.svelte";
import { ui } from "./ui.svelte";

type Load = "idle" | "loading" | "loaded" | "error";

export class SubjectStore {
  view = $state<SubjectView | null>(null);
  status = $state<Load>("idle");
  error = $state<string | null>(null);
  /** false once the engine 404s /subject — it predates cg26: every surface stays hidden */
  supported = $state<boolean | null>(null);
  busy = $state(false);
  /** the last write failed on the admin gate */
  adminRequired = $state(false);
  actionError = $state<string | null>(null);
  /** cg76: the engine is occupied (an import); the write is being asked again, calmly */
  busyNote = $state<string | null>(null);
  /** how many times a busy engine is asked again before the person sees an error */
  maxBusyRetries = 30;
  /** injectable for tests */
  sleep: (ms: number) => Promise<void> = (ms) => new Promise((r) => setTimeout(r, ms));
  private pollTimer: ReturnType<typeof setTimeout> | null = null;
  private computeTimer: ReturnType<typeof setTimeout> | null = null;
  private seq = 0;

  /** cg76: a confirmation is recorded and the graph is still applying it */
  get applying(): boolean {
    return !!this.view?.applying;
  }

  get confirmed(): boolean {
    return this.view?.state === "confirmed" && !!this.view.subject;
  }

  async load(force = false) {
    if (this.status === "loading" && !force) return;
    if (this.status === "loaded" && !force) return;
    if (this.status !== "loaded") this.status = "loading";
    // only the LATEST request may land: a GET that started before a confirm (a document arriving)
    // and answers after it would otherwise put the stale "inferred" view back
    const my = ++this.seq;
    try {
      const v = await subjectApi.get();
      if (my !== this.seq) return;
      this.view = v;
      this.supported = true;
      this.error = null;
      if (v.state === "computing") {
        // first answer for this memory is still being worked out (an import is running): ask again
        this.status = "loading";
        this.scheduleCompute();
        return;
      }
      this.status = "loaded";
    } catch (e) {
      if (my !== this.seq) return;
      if (parseCallError(e).status === 404) {
        this.supported = false;
        this.view = null;
        this.status = "loaded";
        return;
      }
      this.status = "error";
      this.error = errorMessage(e);
    }
  }

  private scheduleCompute(left = 60) {
    clearPoll(this.computeTimer);
    this.computeTimer = pollTimeout(() => {
      this.computeTimer = null;
      if (left > 0) void this.load(true).then(() => {
        if (this.view?.state === "computing") this.scheduleCompute(left - 1);
      });
    }, 2000);
  }

  private failed(e: unknown, what: string) {
    if (isAdminForbidden(e)) {
      this.adminRequired = true;
      this.actionError = null;
    } else {
      this.actionError = errorMessage(e);
      ui.toast("danger", what, errorMessage(e));
    }
  }

  /** Ask `fn` until the engine is no longer occupied: a busy answer (an import holds it) is a
   * reason to wait and ask again, said plainly — not an error, and never "restart the engine". */
  private async whenFree<T>(fn: () => Promise<T>): Promise<T> {
    for (let attempt = 0; ; attempt++) {
      try {
        const r = await fn();
        this.busyNote = null;
        return r;
      } catch (e) {
        if (!isEngineBusy(e) || attempt >= this.maxBusyRetries) {
          this.busyNote = null;
          throw e;
        }
        this.busyNote = "CanonGraph is busy reading your files. Trying again in a moment — nothing is lost.";
        await this.sleep(busyDelayMs(attempt));
      }
    }
  }

  /** Look again every few seconds while the engine still says `applying` (an import can keep it
   * busy for minutes), then tell the graph; if it never says so, the old rule: stop when the weak
   * links moved or after a handful of looks. */
  private pollRefresh(before: number, left = 90) {
    clearPoll(this.pollTimer);
    this.pollTimer = pollTimeout(async () => {
      this.pollTimer = null;
      await this.load(true);
      if (this.view?.applying) {
        if (left > 1) this.pollRefresh(before, left - 1);
        return;
      }
      bus.emit(EVENTS.GRAPH_CHANGED);
    }, left > 80 ? 1500 : 3000);
  }

  async undo() {
    if (this.busy) return;
    this.busy = true;
    this.adminRequired = false;
    this.actionError = null;
    try {
      const r = await this.whenFree(() => subjectApi.undo());
      if (r.undone) ui.toast("ok", "Subject confirmation undone", `${r.subject ?? "The subject"} is a suggestion again, and its weak links are gone.`);
      else ui.toast("info", "Nothing to undo", r.reason ?? "No subject has been confirmed in this project.");
      await this.load(true);
      bus.emit(EVENTS.GRAPH_CHANGED);
      bus.emit(EVENTS.ACTIVITY_CHANGED);
      if (this.view?.applying) this.pollRefresh(this.view?.weak_links ?? 0);
    } catch (e) {
      this.failed(e, "Could not undo the subject");
    } finally {
      this.busy = false;
    }
  }

  async removeLink(entityId: string, label?: string) {
    if (this.busy) return false;
    this.busy = true;
    try {
      const r = await subjectApi.removeLink(entityId);
      const name = this.view?.subject?.name ?? "the subject";
      ui.toast("ok", r.removed ? "Link removed" : "No link to remove", r.removed ? `${label ?? "It"} no longer shows as appearing in ${name}'s documents. No fact changed.` : undefined);
      await this.load(true);
      bus.emit(EVENTS.GRAPH_CHANGED);
      return true;
    } catch (e) {
      ui.toast("danger", "Could not remove the link", errorMessage(e));
      return false;
    } finally {
      this.busy = false;
    }
  }

  async removeAllLinks() {
    if (this.busy) return;
    this.busy = true;
    try {
      const r = await subjectApi.removeAllLinks();
      ui.toast("ok", `${r.removed} weak link${r.removed === 1 ? "" : "s"} removed`, "No fact changed.");
      await this.load(true);
      bus.emit(EVENTS.GRAPH_CHANGED);
    } catch (e) {
      ui.toast("danger", "Could not remove the links", errorMessage(e));
    } finally {
      this.busy = false;
    }
  }

  invalidate() {
    this.seq++;
    clearPoll(this.pollTimer);
    this.pollTimer = null;
    clearPoll(this.computeTimer);
    this.computeTimer = null;
    this.busyNote = null;
    this.view = null;
    this.status = "idle";
    this.adminRequired = false;
    this.actionError = null;
  }
}

export const subjectStore = new SubjectStore();

bus.on(EVENTS.MEMORY_SWITCHED, () => {
  subjectStore.invalidate();
  return subjectStore.load(true);
});
// a first batch landing is what turns "none" into "inferred" — look again (only once ever loaded)
bus.on(EVENTS.DOCUMENTS_CHANGED, (d) => {
  if (subjectStore.status !== "idle" && !subjectStore.busy) {
    return refreshOn("subject", () => (subjectStore.busy ? undefined : subjectStore.load(true)), windowFor(ui.route.screen === "library"), d);
  }
});
bus.on(EVENTS.PROPOSALS_CHANGED, () => {
  if (subjectStore.status !== "idle" && !subjectStore.busy && subjectStore.view?.state !== "confirmed") {
    quiet("subject", () => (subjectStore.busy ? undefined : subjectStore.load(true)), windowFor(ui.route.screen === "library"));
  }
});
