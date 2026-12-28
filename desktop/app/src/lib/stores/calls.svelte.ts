// cg50 — Calls: the list, the open call (its turns) and its digest. Reloads when documents change
// (an import brings calls in) and when the memory switches.

import { bus, EVENTS } from "../bus";
import { quiet } from "../quiet";
import { callsApi, jobActive, type RecheckNotice, type CallDetail, type CallDigest, type CallRow, type SpeakerRow, type TranscribeJob, type TranscriptionStatus } from "../calls";
import { errorMessage, isCancelled, parseCallError } from "../errors";
import { ui } from "./ui.svelte";
import { clearPoll, pollTimeout } from "../visibleTimer";

type Load = "idle" | "loading" | "loaded" | "error";

export class CallsStore {
  status = $state<Load>("idle");
  calls = $state<CallRow[]>([]);
  total = $state(0);
  error = $state<string | null>(null);
  /** an older engine has no calls route: no tab content, no error */
  supported = $state<boolean | null>(null);
  query = $state("");
  selected = $state<string | null>(null);
  /** cg211: the project the open call is filed in when it is not the open project (null = the open one) */
  selectedProject = $state<string | null>(null);
  detail = $state<CallDetail | null>(null);
  detailStatus = $state<Load>("idle");
  detailError = $state<string | null>(null);
  digest = $state<CallDigest | null>(null);
  digestStatus = $state<Load>("idle");
  /** cg52: call transcription (models, settings, the download, the queue of recordings) */
  tx = $state<TranscriptionStatus | null>(null);
  txError = $state<string | null>(null);
  txBusy = $state(false);
  /** naming a speaker: the label being saved, and why a save failed */
  naming = $state<string | null>(null);
  nameError = $state<string | null>(null);
  speakerRows = $state<SpeakerRow[]>([]);
  private started = false;
  private seq = 0;
  /** s2: bumped by every list/recheck read and every project switch; an older reply is dropped */
  private listSeq = 0;
  private recheckSeq = 0;
  private movedSeq = 0;

  /** a project switch: nothing of the previous project's calls stays, and no reply from it lands */
  forgetProject() {
    this.seq++;
    this.listSeq++;
    this.recheckSeq++;
    this.movedSeq++;
    this.calls = [];
    this.total = 0;
    this.status = "idle";
    this.error = null;
    this.selected = null;
    this.selectedProject = null;
    this.detail = null;
    this.detailStatus = "idle";
    this.detailError = null;
    this.digest = null;
    this.digestStatus = "idle";
    this.speakerRows = [];
    this.lastNotCall = null;
    this.lastNotCallProject = null;
    this.recheck = { moved: [], line: null };
    this.movedAll = [];
  }
  private txTimer: ReturnType<typeof setTimeout> | null = null;
  private wasActive = false;

  get jobs(): TranscribeJob[] {
    return this.tx?.jobs ?? [];
  }
  get busyJobs(): number {
    return this.jobs.filter(jobActive).length;
  }
  get downloading(): boolean {
    return this.tx?.download?.state === "downloading";
  }

  /** s3a: who is showing call progress (the Calls screen, the Settings call panel). The transcription
   * poll and the re-check read run only while at least one is mounted; each names itself so a repeat
   * call counts once. A one-off read (a recording just handed over) still works with no viewer. */
  private viewers = new Set<string>();
  get watched(): boolean {
    return this.viewers.size > 0;
  }
  watch(viewer = "screen") {
    this.viewers.add(viewer);
    void this.loadTx(); // a viewer arriving reads at once (the poll starts, or restarts its clock)
  }
  unwatch(viewer = "screen") {
    this.viewers.delete(viewer);
    if (this.viewers.size > 0) return;
    clearPoll(this.txTimer);
    this.txTimer = null;
  }

  /** The status, then again soon while anything is running (a download or a recording). */
  async loadTx() {
    void this.loadRecheck();                       // cg323: the engine may have moved a document in the background
    try {
      this.tx = await callsApi.transcription();
      this.txError = null;
    } catch (e) {
      if (parseCallError(e).status !== 404) this.txError = errorMessage(e);
    }
    const active = this.busyJobs > 0 || this.downloading;
    if (this.wasActive && !active) void this.load();       // a recording finished: it is a call now
    this.wasActive = active;
    clearPoll(this.txTimer);
    this.txTimer = this.viewers.size > 0 ? pollTimeout(() => void this.loadTx(), active ? 1200 : 8000) : null;
  }

  private async txDo(fn: () => Promise<TranscriptionStatus | unknown>) {
    this.txBusy = true;
    this.txError = null;
    try {
      const r = await fn();
      if (r && typeof r === "object" && "jobs" in (r as object)) this.tx = r as TranscriptionStatus;
      else await this.loadTx();
    } catch (e) {
      this.txError = errorMessage(e);
    } finally {
      this.txBusy = false;
    }
    await this.loadTx();
  }
  /** Settings: turn call transcription on (downloads the models once) or off. */
  setEnabled(on: boolean) { return this.txDo(() => callsApi.setTranscription({ enabled: on })); }
  setKeepAudio(on: boolean) { return this.txDo(() => callsApi.setTranscription({ keep_audio: on })); }
  cancelDownload() { return this.txDo(() => callsApi.setTranscription({ cancel_download: true })); }
  removeModels() { return this.txDo(() => callsApi.removeModels()); }
  cancelJob(id: string) { return this.txDo(() => callsApi.jobAction("cancel", id)); }
  retryJob(id: string) { return this.txDo(() => callsApi.jobAction("retry", id)); }
  clearJobs() { return this.txDo(() => callsApi.jobAction("clear")); }
  /** recordings picked in the Calls tab (the general drop zone reaches the same queue) */
  async transcribe(paths: string[], unsorted = false) {
    this.txBusy = true;
    this.txError = null;
    try {
      const r = await callsApi.transcribe(paths, unsorted);
      if (r.refused?.length) this.txError = r.refused[0].reason;
    } catch (e) {
      this.txError = errorMessage(e);
    } finally {
      this.txBusy = false;
    }
    await this.loadTx();
  }

  /** Give "Speaker 1" a name (empty undoes it). The call is re-read under the new name. */
  /** cg208: "This is not a call" - the call record goes, the file stays a document; Undo in the toast. */
  async notACall(id: string): Promise<boolean> {
    try {
      const project = this.selectedProject;       // cg281: the call's own project when it is not the open one
      const r = await callsApi.notACall(id, project);
      await this.open(null);
      await this.load();
      bus.emit(EVENTS.DOCUMENTS_CHANGED, { source: "calls" });
      ui.toast("ok", "Not a call", `It is an ordinary document of ${project ? `the project “${project}”` : "this project"} now.` + (r.undo ? " You can undo this until you close the app." : ""), 12000);
      if (r.undo) {
        this.lastNotCall = id;
        this.lastNotCallProject = project;
      }
      return true;
    } catch (e) {
      // Cancel in the system's own question: nothing was sent, nothing to say
      if (!isCancelled(e)) ui.toast("danger", "Could not change it", errorMessage(e));
      return false;
    }
  }

  /** cg323: the one quiet line when the re-check moved documents back out of the calls */
  recheck = $state<RecheckNotice>({ moved: [], line: null });

  async loadRecheck() {
    const my = ++this.recheckSeq;
    try {
      const r = await callsApi.recheck();
      if (my === this.recheckSeq) this.recheck = r;
    } catch {
      /* an older engine has no such route: no line */
    }
  }

  /** cg331: every document the re-check moved and the person has not undone (dismissed ones too), for the Documents screen */
  movedAll = $state<RecheckNotice["moved"]>([]);

  async loadMovedAll() {
    const my = ++this.movedSeq;
    try {
      const r = (await callsApi.recheckAll()).moved.filter((m) => m.can_undo);
      if (my === this.movedSeq) this.movedAll = r;
    } catch {
      if (my === this.movedSeq) this.movedAll = [];
    }
  }

  /** the moved document with this id, when it can be put back as a call */
  movedFor(docId: string): RecheckNotice["moved"][number] | undefined {
    return this.movedAll.find((m) => m.doc_id === docId && m.can_undo);
  }

  async thisIsACall(row: RecheckNotice["moved"][number]): Promise<boolean> {
    const ok = await this.undoRecheck(row);
    await this.loadMovedAll();
    return ok;
  }

  async recheckSeen() {
    this.recheck = { moved: [], line: null };
    try {
      await callsApi.recheckSeen();
    } catch (e) {
      ui.toast("danger", "Could not change it", errorMessage(e));
    }
  }

  /** "Undo": the moved document is read as a call again (at the person's word). cg327: `row` names which
   *  one when several were moved (the first otherwise). */
  async undoRecheck(row: RecheckNotice["moved"][number] | null = null): Promise<boolean> {
    const m = row ?? this.recheck.moved[0];
    if (!m) return false;
    try {
      await callsApi.recheckUndo(m.doc_id, m.project);
      await this.loadRecheck();
      await this.load();
      bus.emit(EVENTS.DOCUMENTS_CHANGED, { source: "calls" });
      return true;
    } catch (e) {
      ui.toast("danger", "Could not undo", errorMessage(e));
      return false;
    }
  }

  /** cg378: "Treat as a call" on a transcribed recording that came with documents. */
  async treatAsCall(id: string): Promise<boolean> {
    try {
      await callsApi.treatAsCall(id);
      await this.load();
      bus.emit(EVENTS.DOCUMENTS_CHANGED, { source: "calls" });
      ui.toast("ok", "Added to Calls", "It is listed in Calls now.");
      return true;
    } catch (e) {
      ui.toast("danger", "Could not treat it as a call", errorMessage(e));
      return false;
    }
  }

  /** cg378: "Treat as a document" on a call made from a recording file: a plain switch, nothing is deleted. */
  async treatAsDocument(id: string): Promise<boolean> {
    try {
      await callsApi.treatAsDocument(id, this.selectedProject);
      await this.open(null);
      await this.load();
      bus.emit(EVENTS.DOCUMENTS_CHANGED, { source: "calls" });
      ui.toast("ok", "Kept as a document", "It is in Documents now. Its notes and summary are kept.");
      return true;
    } catch (e) {
      ui.toast("danger", "Could not change it", errorMessage(e));
      return false;
    }
  }

  lastNotCall = $state<string | null>(null);
  lastNotCallProject = $state<string | null>(null);

  async undoNotACall(): Promise<boolean> {
    const id = this.lastNotCall;
    if (!id) return false;
    try {
      const project = this.lastNotCallProject;
      await callsApi.undoNotACall(id, project);
      this.lastNotCall = null;
      this.lastNotCallProject = null;
      await this.load();
      bus.emit(EVENTS.DOCUMENTS_CHANGED, { source: "calls" });
      await this.open(id, project);
      return true;
    } catch (e) {
      ui.toast("danger", "Could not undo", errorMessage(e));
      return false;
    }
  }

  async nameSpeaker(label: string, name: string): Promise<boolean> {
    const id = this.selected;
    if (!id) return false;
    this.naming = label;
    this.nameError = null;
    try {
      const r = await callsApi.nameSpeaker(id, label, name, this.selectedProject);
      this.speakerRows = r.speakers ?? [];
      await this.reopen();
      void this.load();
      return true;
    } catch (e) {
      this.nameError = errorMessage(e);
      return false;
    } finally {
      this.naming = null;
    }
  }
  /** Re-read the open call without blanking it. */
  async reopen() {
    const id = this.selected;
    if (!id) return;
    const mine = ++this.seq;
    try {
      const d = await callsApi.get(id, "", 2000, this.selectedProject);
      if (mine === this.seq) this.detail = d;
      if (!id.startsWith("@")) {
        const g = await callsApi.digest(id, this.selectedProject);
        if (mine === this.seq) this.digest = g;
      }
    } catch (e) {
      if (mine === this.seq) this.detailError = errorMessage(e);
    }
  }

  async load() {
    const my = ++this.listSeq;
    if (this.status === "idle") this.status = "loading";
    try {
      const r = await callsApi.list(this.query);
      if (my !== this.listSeq) return;
      this.calls = r.calls ?? [];
      this.total = r.total ?? this.calls.length;
      this.supported = true;
      this.status = "loaded";
      this.error = null;
      if (this.viewers.size > 0) void this.loadRecheck(); // only the Calls screen draws the notice; it reads it when it opens
    } catch (e) {
      if (my !== this.listSeq) return;
      if (parseCallError(e).status === 404) {
        this.supported = false;
        this.status = "loaded";
      } else {
        this.status = "error";
        this.error = errorMessage(e);
      }
    }
  }

  async search(q: string) {
    this.query = q;
    await this.load();
  }

  /** Open a call: its turns first (fast), its digest after (it reads the other documents). */
  async open(id: string | null, project: string | null = null) {
    this.selected = id;
    this.selectedProject = id ? project : null;
    this.detail = null;
    this.digest = null;
    this.detailError = null;
    if (!id) {
      this.detailStatus = "idle";
      this.digestStatus = "idle";
      return;
    }
    const mine = ++this.seq;
    this.detailStatus = "loading";
    this.digestStatus = "loading";
    try {
      const d = await callsApi.get(id, "", 2000, project);
      if (mine !== this.seq) return;
      this.detail = d;
      this.detailStatus = "loaded";
    } catch (e) {
      if (mine !== this.seq) return;
      this.detailStatus = "error";
      this.detailError = errorMessage(e);
    }
    if (id.startsWith("@")) {                       // in no project: nothing of any project to compare with
      this.digestStatus = "loaded";
      return;
    }
    try {
      const g = await callsApi.digest(id, project);
      if (mine !== this.seq) return;
      this.digest = g;
      this.digestStatus = "loaded";
    } catch {
      if (mine !== this.seq) return;
      this.digestStatus = "error";
    }
  }

  /** The rest of a long call (the first page is capped by the engine). */
  async loadMore() {
    const d = this.detail;
    if (!d || !d.more) return;
    const last = d.lines[d.lines.length - 1]?.n ?? 0;
    const mine = this.seq;
    try {
      const next = await callsApi.get(this.selected ?? d.doc_id, `turns ${last + 1}-`, 2000, this.selectedProject);
      if (mine !== this.seq || !this.detail) return;
      this.detail = { ...this.detail, lines: [...this.detail.lines, ...next.lines], more: next.more };
    } catch (e) {
      this.detailError = errorMessage(e);
    }
  }

  start() {
    this.wire();
    if (!this.listWanted) {
      this.listWanted = true;
      void this.load();
    }
  }

  /** s8: the calls list is read when something needs it (the Calls screen, a What changed citation), not at launch */
  private listWanted = false;
  wire() {
    if (this.started) return;
    this.started = true;
    bus.on(EVENTS.DOCUMENTS_CHANGED, () => { if (this.listWanted) quiet("calls", () => this.load(), 1200); });
    bus.on(EVENTS.MEMORY_SWITCHED, () => {
      this.forgetProject();
      if (this.listWanted) void this.load();
    });
  }

  /** Resolves once the list has been read (reads it first if nothing has asked yet). */
  async ensureList() {
    this.wire();
    if (!this.listWanted || this.status !== "loaded") {
      this.listWanted = true;
      await this.load();
    }
  }
}

export const callsStore = new CallsStore();
// s8 review: subscribe at launch (so a project switch always clears the old project's list); the READ stays lazy
callsStore.wire();
