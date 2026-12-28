// cg211 — the running list of every call on this Mac: All · Not filed · This project, a search box,
// paging, several calls picked and filed at once, one taken out of a project. The engine does the
// work cheaply (no transcript is read to draw a row); this store only holds what was asked for.
// Reloads when documents change, when the project switches, and every few seconds while a call is
// still being transcribed.

import { bus, EVENTS } from "../bus";
import { refreshOn, windowFor } from "../quiet";
import { clearPoll, pollTimeout } from "../visibleTimer";
import { listApi, fileOutcome, fileable, uniqueByKey, type FileManyReply, type CallListPage, type CallTab, type ListedCall, type SummaryQueue, type IdleState } from "../calllist";
import { errorMessage, isCancelled } from "../errors";
import { recApi } from "../recorder";
import { memory } from "./memory.svelte";
import { ui } from "./ui.svelte";

type Load = "idle" | "loading" | "loaded" | "error";

export class CallListStore {
  rows = $state<ListedCall[]>([]);
  total = $state(0);
  notFiled = $state(0);
  /** cg259: calls that live in archived projects (a count; they are not listed) */
  archivedCalls = $state(0);
  status = $state<Load>("idle");
  error = $state<string | null>(null);
  tab = $state<CallTab>("all");
  query = $state("");
  /** keys of the calls ticked for filing */
  selected = $state<Set<string>>(new Set());
  /** a line says what the last filing did */
  outcome = $state<{ text: string; ok: boolean } | null>(null);
  busy = $state(false);
  /** what the last filing answered, per id (the page opens the call where it is now) */
  lastReply = $state<FileManyReply | null>(null);
  loadingMore = $state(false);
  private started = false;
  private seq = 0;
  private timer: ReturnType<typeof setTimeout> | null = null;

  get project(): string | null {
    return memory.active;
  }
  get hasMore(): boolean {
    return this.rows.length < this.total;
  }
  /** cg279: how many older calls wait for a written summary, and whether that is paused */
  summaryQueue = $state<SummaryQueue | null>(null);
  idle = $state<IdleState | null>(null);
  get inFlight(): boolean {
    return this.rows.some((r) => r.state === "transcribing" || r.state === "recording" || r.writing) || !!this.summaryQueue?.writing;
  }
  get selectedRows(): ListedCall[] {
    return fileable(this.rows, this.selected);
  }

  private q(offset = 0) {
    return { tab: this.tab, project: this.project, query: this.query, offset };
  }

  /** Read the first page again (keeps what is on screen while it loads). */
  async load() {
    const mine = ++this.seq;
    if (this.status === "idle") this.status = "loading";
    try {
      const r: CallListPage = await listApi.all(this.q());
      if (mine !== this.seq) return;
      this.rows = uniqueByKey(r.calls ?? []);
      this.total = r.total ?? this.rows.length;
      this.notFiled = r.not_filed ?? 0;
      this.archivedCalls = r.archived_calls ?? 0;
      this.summaryQueue = r.summary_queue ?? null;
      this.idle = r.idle ?? null;
      this.status = "loaded";
      this.error = null;
      const keys = new Set(this.rows.map((x) => x.key));
      if ([...this.selected].some((k) => !keys.has(k))) this.selected = new Set([...this.selected].filter((k) => keys.has(k)));
    } catch (e) {
      if (mine !== this.seq) return;
      if (this.status !== "loaded") {
        this.status = "error";
        this.error = errorMessage(e);
      }
    }
    this.schedule();
  }

  private schedule() {
    clearPoll(this.timer);
    this.timer = this.inFlight ? pollTimeout(() => void this.load(), 3000) : null;
  }

  /** cg279: pause (or resume) the background writing of summaries for older calls */
  async setCatchupPaused(paused: boolean) {
    try {
      await recApi.saveSettings({ summary_catchup_paused: paused });
      await this.load();
    } catch (e) {
      ui.toast("danger", "Could not change that", errorMessage(e));
    }
  }

  async more() {
    if (this.loadingMore || !this.hasMore) return;
    this.loadingMore = true;
    try {
      const r = await listApi.all(this.q(this.rows.length));
      const have = new Set(this.rows.map((x) => x.key));
      this.rows = uniqueByKey([...this.rows, ...(r.calls ?? []).filter((x) => !have.has(x.key))]);
      this.total = r.total ?? this.total;
    } catch (e) {
      ui.toast("danger", "Could not load more calls", errorMessage(e));
    } finally {
      this.loadingMore = false;
    }
  }

  setTab(tab: CallTab) {
    if (tab === this.tab) return;
    this.tab = tab;
    this.selected = new Set();
    void this.load();
  }

  setQuery(q: string) {
    this.query = q;
    void this.load();
  }

  toggle(key: string, on?: boolean) {
    const next = new Set(this.selected);
    const want = on ?? !next.has(key);
    if (want) next.add(key);
    else next.delete(key);
    this.selected = next;
  }

  clearSelection() {
    this.selected = new Set();
  }

  /** File the ticked calls (or the given ids) into one project; says per call what happened. */
  async file(project: string, ids?: string[], reload = true): Promise<boolean> {
    const picked = ids ?? this.selectedRows.map((r) => r.id);
    if (!picked.length || this.busy) return false;
    this.busy = true;
    this.outcome = null;
    try {
      const r = await listApi.fileMany(picked, project);
      this.lastReply = r;
      this.outcome = fileOutcome(r);
      this.selected = new Set();
      // cg221: one reload, ours: the bus event would start a second one while `busy` is set
      bus.emit(EVENTS.DOCUMENTS_CHANGED, { source: "calls" });
      if (reload) await this.load();
      return r.failed === 0;
    } catch (e) {
      this.outcome = { text: errorMessage(e), ok: false };
      return false;
    } finally {
      this.busy = false;
    }
  }

  /** Take a call out of a project (the shell asks first); it stays on the list, not filed. */
  async unfile(row: Pick<ListedCall, "id" | "project">, reload = true): Promise<string | null> {
    if (!row.project || this.busy) return null;
    this.busy = true;
    this.outcome = null;
    try {
      const r = await listApi.unfile(row.id, row.project);
      this.outcome = { text: `Taken out of ${row.project}. It is on your list, not filed.`, ok: true };
      bus.emit(EVENTS.DOCUMENTS_CHANGED, { source: "calls" });
      if (reload) await this.load();
      return r.job_id;
    } catch (e) {
      if (!isCancelled(e)) this.outcome = { text: errorMessage(e), ok: false };
      return null;
    } finally {
      this.busy = false;
    }
  }

  /** Move: file into the new project first, then take it out of the old one. */
  async move(row: Pick<ListedCall, "id" | "project">, to: string): Promise<boolean> {
    if (!row.project) return this.file(to, [row.id]);
    const from = row.project;
    const kept = await this.unfile(row, false);          // the call is a kept call again, under the job's id
    if (!kept) {
      await this.load();
      return false;
    }
    const ok = await this.file(to, [kept]);              // the one reload of a move
    if (ok) this.outcome = { text: `Moved from ${from} to ${to}.`, ok: true };
    return ok;
  }

  start() {
    if (this.started) return;
    this.started = true;
    void this.load();
    // s8: folded (a burst, or an import ticking once a second, is one read; the last one still runs); a screen not open waits longer
    bus.on(EVENTS.DOCUMENTS_CHANGED, (d) => {
      if (this.busy) return; // our own filing reloads once itself (checked when the event arrives, not when the folded timer fires)
      refreshOn("callList", () => this.load(), windowFor(ui.route.screen === "calls"), d);
    });
    bus.on(EVENTS.MEMORY_SWITCHED, () => {
      this.status = "idle";
      this.rows = [];
      this.selected = new Set();
      void this.load();
    });
  }
}

export const callList = new CallListStore();
