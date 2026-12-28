// cg259 — the Archived group and the archive / restore job. The engine runs the job (it survives a
// page reload); this store lists, starts, polls while it runs, and cancels.
import { api } from "../api";
import { pollTimeout } from "../visibleTimer";
import { errorMessage, isEngineBusy, isUnreachable } from "../errors";
import type { ArchiveJob, ArchivePreview, ArchivedRow } from "../archive";
import { memory } from "./memory.svelte";
import { ui } from "./ui.svelte";

const POLL_MS = 1200;
const LOAD_RETRIES = 6;
const LOAD_RETRY_MS = 2500;

class ArchiveStore {
  rows = $state<ArchivedRow[]>([]);
  archivedCalls = $state(0);
  job = $state<ArchiveJob | null>(null);
  preview = $state<{ name: string; status: "loading" | "ready" | "starting"; data: ArchivePreview | null; error: string | null } | null>(null);
  deleting = $state<{ id: string; busy: boolean; error: string | null } | null>(null);
  error = $state<string | null>(null);
  private timer: ReturnType<typeof setTimeout> | null = null;
  private seenRunning = false;

  get running(): boolean {
    return this.job?.state === "running";
  }

  /** cg366: an engine that is still starting or busy is not an error here. The line said "It will try
   *  again on its own" and never did, and it stayed after the engine was back. Now it does try again
   *  (a few times, quietly), and a list that loads clears whatever an earlier try left. */
  async load(tries = 0) {
    try {
      const r = await api.archiveInfo();
      this.rows = r.archived ?? [];
      this.archivedCalls = r.archived_calls ?? 0;
      this.error = null;
      this.apply(r.job ?? null);
    } catch (e) {
      if ((isUnreachable(e) || isEngineBusy(e)) && tries < LOAD_RETRIES) {
        setTimeout(() => void this.load(tries + 1), LOAD_RETRY_MS);
        return;
      }
      this.error = errorMessage(e);
    }
  }

  private apply(job: ArchiveJob | null) {
    const was = this.seenRunning;
    this.job = job;
    this.seenRunning = job?.state === "running";
    if (this.seenRunning) this.schedule();
    else if (was) void this.finished(job);
  }

  private schedule() {
    if (this.timer) return;
    this.timer = pollTimeout(() => {
      this.timer = null;
      void this.load();
    }, POLL_MS);
  }

  private async finished(job: ArchiveJob | null) {
    // the project list and the Archived group both changed on disk
    await memory.reloadAll();
    try {
      const r = await api.archiveInfo();
      this.rows = r.archived ?? [];
      this.archivedCalls = r.archived_calls ?? 0;
    } catch {
      /* the next load will say */
    }
    if (job?.state === "done") ui.toast("ok", job.kind === "archive" ? (job.result?.warning ? `Archived ${job.name}. ${job.result.warning}` : `Archived ${job.name}`) : `Restored ${job.result?.as ?? job.name}`);
  }

  async startPreview(name: string) {
    this.preview = { name, status: "loading", data: null, error: null };
    try {
      const data = await api.archivePreview(name);
      if (this.preview?.name === name) this.preview = { name, status: "ready", data, error: null };
    } catch (e) {
      if (this.preview?.name === name) this.preview = { name, status: "ready", data: null, error: errorMessage(e) };
    }
  }

  async confirm() {
    const p = this.preview;
    if (!p) return;
    this.preview = { ...p, status: "starting", error: null };
    try {
      const j = await api.archiveStart(p.name);
      this.preview = null;
      this.apply(j);
    } catch (e) {
      // Cancel in the system dialog Rust shows first: back to the panel, no error
      this.preview = { ...p, status: "ready", error: errorMessage(e) };
    }
  }

  async restore(id: string) {
    this.error = null;
    try {
      this.apply(await api.archiveRestore(id));
    } catch (e) {
      this.error = errorMessage(e);
    }
  }

  async cancel() {
    try {
      await api.archiveCancel();
      await this.load();
    } catch (e) {
      this.error = errorMessage(e);
    }
  }

  async deleteArchive(id: string) {
    this.deleting = { id, busy: true, error: null };
    try {
      await api.archiveDelete(id, true);
      this.deleting = null;
      await this.load();
    } catch (e) {
      this.deleting = { id, busy: false, error: errorMessage(e) };
    }
  }

  dismiss() {
    if (!this.running) this.job = null;
  }
}

export const archiveStore = new ArchiveStore();
