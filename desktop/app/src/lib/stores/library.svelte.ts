// Library: the document register, one open document, its findings, removal, and the agent handoff.

import { api, clientsConnect, shell } from "../api";
import { bus, EVENTS } from "../bus";
import { quiet, refreshOn, windowFor } from "../quiet";
import { ui } from "./ui.svelte";
import { errorMessage, errorReason, isAborted, isCancelled } from "../errors";
import { screenSignal } from "../scope";
import { failureOf, isUpdating, NOTE_STILL, NOTE_UPDATING, QuietRetry } from "../calm";
import { agentBlockedReason, agentWorkingDirectory, desktopAgentState, desktopOpenNotice, isDesktopAgent, launchFailureText, launchRefusal, type HandoffMode } from "../handoff";
import type { ConnectRow, DocumentRow, Proposal, RemovalPreview } from "../types";
import { dateApi, type DateFilter } from "../docdates";
import { analysisApi } from "../analysis";

const MAX_DETAIL_CHARS = 2_000_000;
type Load = "idle" | "loading" | "loaded" | "error";

export interface Handoff {
  docId: string | null;
  mode: HandoffMode;
  autoMode: HandoffMode;
  purpose: string;
  status: "ready" | "launching" | "launched";
  error: string | null;
  launched: string | null;
  /** set after a DESKTOP-app open: the sentence to show instead of "is reading this document" */
  notice: string | null;
  recordError: string | null;
  prompt: string | null;
  promptFor: HandoffMode | null;
  promptStatus: Load;
}

/** The engine pages by doc_id, in order. The first page is the head of that order: its rows replace the same
 * rows already held, rows held inside its range but missing from it were removed, and the rows paged in
 * beyond it stay. `keptPaged`: some rows beyond the first page were kept, so the paging cursor stays. */
export function mergeFirstPage(held: DocumentRow[], first: DocumentRow[], truncated: boolean): { rows: DocumentRow[]; keptPaged: boolean } {
  if (!truncated) return { rows: first, keptPaged: false };
  const ids = new Set(first.map((d) => d.doc_id));
  let last = -1;
  held.forEach((d, i) => { if (ids.has(d.doc_id)) last = i; });
  const lastId = first.length ? first[first.length - 1].doc_id : "";
  const beyond = last >= 0 ? held.slice(last + 1) : held.filter((d) => d.doc_id > lastId);
  const rest = beyond.filter((d) => !ids.has(d.doc_id));
  return { rows: [...first, ...rest], keptPaged: rest.length > 0 };
}

export class LibraryStore {
  docs = $state<DocumentRow[]>([]);
  docsTotal = $state<number | null>(null);
  docsTruncated = $state(false);
  status = $state<Load>("idle");
  error = $state<string | null>(null);
  /** cg151: CanonGraph is busy and there is nothing to show yet — a calm waiting state, not an error */
  waiting = $state(false);
  /** cg151: a quiet line over data that is the last known, while a refresh is under way */
  note = $state<string | null>(null);
  private retry = new QuietRetry(() => this.load());
  /** doc_id → proposals citing it, across every status (from the engine's facets) */
  findings = $state<Record<string, number>>({});
  query = $state("");
  sort = $state<"added" | "date" | "name" | "chunks" | "findings">("added");
  /** 2.6: All / Older / Undated */
  dateFilter = $state<DateFilter>("all");
  /** 2.6: register-wide counts from the engine (null on an engine without dates) */
  dateCounts = $state<{ dated: number; undated: number; older: number } | null>(null);
  /** 2.6: the document-date correction in flight on the open document */
  dateEdit = $state<{ status: "idle" | "saving"; error: string | null }>({ status: "idle", error: null });

  // ---- detail ----
  detailId = $state<string | null>(null);
  detailText = $state("");
  detailStatus = $state<Load>("idle");
  detailError = $state<string | null>(null);
  detailTruncated = $state(false);
  detailNextOffset = $state<number | null>(null);
  detailBase = $state(0);
  detailTotal = $state<number | null>(null);
  detailCapped = $state(false);
  highlight = $state<{ start: number; end: number } | null>(null);
  scrollPending = $state(false);
  detailFindings = $state<Proposal[]>([]);
  detailFindingsStatus = $state<Load>("idle");
  private gen = 0;

  // ---- removal ----
  removal = $state<{ docId: string; status: Load | "removing"; preview: RemovalPreview | null; error: string | null } | null>(null);

  // ---- handoff ----
  handoff = $state<Handoff | null>(null);

  get detailMeta(): DocumentRow | null {
    return this.docs.find((d) => d.doc_id === this.detailId) ?? null;
  }

  cursor = $state<string | null>(null);
  loadingMore = $state(false);
  /** why the last "Load more" failed (null = it did not) */
  moreError = $state<string | null>(null);
  /** s2: bumped by every list read and every project switch; an older reply is dropped */
  private listSeq = 0;
  /** s2 round 2: its own sequence for "Load more", so a refresh landing while a page is out does not drop it */
  private pageSeq = 0;

  async load() {
    const my = ++this.listSeq;
    this.status = this.docs.length ? "loaded" : "loading";
    try {
      // s2 round 2: a refresh reads the FIRST page only and merges it into the rows already paged in
      const res = await api.documents({ limit: 200 });
      if (my !== this.listSeq) return;
      const first = res?.documents ?? [];
      const truncated = !!res?.truncated;
      const merged = mergeFirstPage(this.docs, first, truncated);
      // Engines since Phase 3a count findings per row; older ones need the proposal facets.
      const perRow = first.length > 0 && first.every((d) => d.findings);
      const facets = perRow ? null : await api.proposals({ status: "all", limit: 1, facets: true }).catch(() => null);
      if (my !== this.listSeq) return;
      this.docs = merged.rows;
      this.docsTotal = typeof res?.total === "number" ? res.total : null;
      // s2 round 3: the paging state ALWAYS comes from the reply. The rows kept beyond the first page are for
      // display only; a list that grew past a page must get its "Load more" back, and every document stay reachable.
      this.docsTruncated = truncated;
      this.cursor = res?.cursor ?? null;
      this.moreError = null;
      this.dateCounts = res?.dates ?? null;
      const f: Record<string, number> = {};
      if (perRow) {
        const left = new Set(merged.rows.map((d) => d.doc_id));
        for (const [id, n] of Object.entries(this.findings)) if (left.has(id)) f[id] = n;
        for (const d of first) f[d.doc_id] = d.findings!.total;
      } else for (const d of facets?.facets?.documents ?? []) f[d.doc_id] = d.count;
      this.findings = f;
      this.status = "loaded";
      this.error = null;
      this.waiting = false;
      this.note = isUpdating(res) ? NOTE_UPDATING : null;
      this.retry.reset();
    } catch (e) {
      if (my !== this.listSeq) return;
      const how = failureOf(e, this.docs.length > 0);
      if (how === "keep") {
        this.status = "loaded";
        this.note = NOTE_STILL;
        this.retry.schedule();
      } else if (how === "wait") {
        this.status = "loading";
        this.waiting = true;
        this.error = null;
        this.retry.schedule();
      } else {
        this.status = "error";
        this.error = errorMessage(e);
        this.waiting = false;
      }
    }
  }

  /** "Try again" on the waiting state: ask now instead of waiting for the next quiet try */
  retryNow() {
    this.retry.cancel();
    return this.load();
  }

  /** Next page of the register (the engine pages by doc_id cursor). */
  async loadMoreDocs() {
    if (!this.cursor || this.loadingMore) return;
    this.loadingMore = true;
    this.moreError = null;
    const my = this.pageSeq;
    try {
      // A refresh puts the cursor back at the end of the first page, so a page may hold only rows already
      // shown: read on (at most 20 pages a click) until something new arrives or the register ends.
      let cursor: string | null = this.cursor;
      for (let n = 0; cursor && n < 20; n++) {
        const res = await api.documents({ limit: 200, cursor });
        if (my !== this.pageSeq) return; // the project changed meanwhile
        const more = res?.documents ?? [];
        const have = new Set(this.docs.map((x) => x.doc_id));
        const fresh = more.filter((d) => !have.has(d.doc_id));
        if (fresh.length) this.docs = [...this.docs, ...fresh];
        for (const d of more) if (d.findings) this.findings = { ...this.findings, [d.doc_id]: d.findings.total };
        this.docsTruncated = !!res?.truncated;
        cursor = this.cursor = res?.cursor ?? null;
        if (fresh.length) break;
      }
    } catch (e) {
      if (my === this.pageSeq) this.moreError = errorMessage(e);
    } finally {
      if (my === this.pageSeq) this.loadingMore = false;
    }
  }

  /** 2.6: correct the open document's date (`date` = what the person typed) or, with `null`, go back
   * to the automatic date. The row is patched in place; everything that shows dates refetches. */
  async setDate(docId: string, date: string | null): Promise<boolean> {
    if (date !== null && !date.trim()) {
      this.dateEdit = { status: "idle", error: "Type a date, e.g. Feb 2021, 2021-02-15 or Q3 2025-26" };
      return false;
    }
    this.dateEdit = { status: "saving", error: null };
    try {
      const res = date === null ? await dateApi.revert(docId) : await dateApi.set(docId, date.trim());
      this.docs = this.docs.map((d) => (d.doc_id === docId ? { ...d, as_of: res?.as_of ?? null, older: res?.older ?? null } : d));
      this.dateEdit = { status: "idle", error: null };
      bus.emit(EVENTS.DOCUMENTS_CHANGED);
      bus.emit(EVENTS.GRAPH_CHANGED);
      bus.emit(EVENTS.ACTIVITY_CHANGED);
      return true;
    } catch (e) {
      this.dateEdit = { status: "idle", error: errorMessage(e) };
      return false;
    }
  }

  /** G1: mark the document as "our analysis" (or hand it back to its automatic type). The row is
   * patched in place; conflicts are re-classified, so everything that shows them refetches. */
  analysisEdit = $state<{ status: "idle" | "saving"; error: string | null }>({ status: "idle", error: null });
  async setOurAnalysis(docId: string, on: boolean): Promise<boolean> {
    this.analysisEdit = { status: "saving", error: null };
    try {
      const res = await analysisApi.set(docId, on);
      this.docs = this.docs.map((d) => (d.doc_id === docId ? { ...d, doc_type: res?.doc_type ?? null } : d));
      this.analysisEdit = { status: "idle", error: null };
      bus.emit(EVENTS.DOCUMENTS_CHANGED);
      bus.emit(EVENTS.GRAPH_CHANGED);
      bus.emit(EVENTS.ACTIVITY_CHANGED);
      return true;
    } catch (e) {
      this.analysisEdit = { status: "idle", error: errorMessage(e) };
      return false;
    }
  }

  get extractingCount(): number {
    return this.docs.filter((d) => d.extraction?.state === "queued" || d.extraction?.state === "running").length;
  }

  invalidate() {
    this.gen++;
    this.listSeq++;
    this.pageSeq++;
    this.loadingMore = false;
    this.moreError = null;
    this.cursor = null;
    this.docsTotal = null;
    this.docsTruncated = false;
    this.docs = [];
    this.findings = {};
    this.status = "idle";
    this.detailId = null;
    this.detailText = "";
    this.detailStatus = "idle";
    this.highlight = null;
    this.removal = null;
    this.handoff = null;
    this.detailFindings = [];
  }

  // ---- detail ------------------------------------------------------------------------------------

  /** Open a document, optionally landing on a span (a citation click). Generation-guarded: a second
   * open landing mid-fetch makes the first one's late chunks inert. */
  async openDetail(docId: string, charStart?: number, charEnd?: number) {
    const my = ++this.gen;
    this.detailId = docId;
    this.detailText = "";
    this.detailError = null;
    this.detailTruncated = false;
    this.detailNextOffset = null;
    this.detailCapped = false;
    this.detailStatus = "loading";
    const hasSpan = typeof charStart === "number" && charStart >= 0;
    // Open a little BEFORE the span so the highlight sits in context rather than at the very top.
    this.detailBase = hasSpan ? Math.max(0, charStart! - 1200) : 0;
    this.highlight = hasSpan
      ? { start: charStart!, end: typeof charEnd === "number" && charEnd > charStart! ? charEnd : charStart! }
      : null;
    this.scrollPending = hasSpan;
    void this.loadFindings(docId, my);
    await this.loadChunk(this.detailBase, my);
    let guard = 0;
    while (
      my === this.gen &&
      this.highlight &&
      this.detailTruncated &&
      this.detailBase + this.detailText.length < this.highlight.end &&
      guard++ < 10
    ) {
      await this.loadChunk(this.detailNextOffset ?? 0, my);
    }
  }

  async loadMore() {
    if (this.detailNextOffset == null) return;
    await this.loadChunk(this.detailNextOffset, this.gen);
  }

  private async loadChunk(offset: number, generation: number) {
    if (generation !== this.gen || !this.detailId) return;
    this.detailStatus = "loading";
    try {
      const res = await api.document(this.detailId, offset, undefined, screenSignal());
      if (generation !== this.gen) return;
      const incoming = res?.text ?? "";
      const room = MAX_DETAIL_CHARS - this.detailText.length;
      const capped = incoming.length > room;
      this.detailText += capped ? incoming.slice(0, Math.max(0, room)) : incoming;
      this.detailTotal = typeof res?.total_chars === "number" ? res.total_chars : null;
      this.detailCapped = this.detailCapped || capped;
      this.detailTruncated = capped ? false : !!res?.truncated;
      this.detailNextOffset = capped ? null : (res?.next_offset ?? null);
      this.detailStatus = "loaded";
    } catch (e) {
      if (generation !== this.gen) return;
      if (isAborted(e)) {
        // the person left the screen: drop the result; the next visit asks again
        this.detailStatus = "idle";
        return;
      }
      this.detailStatus = "error";
      this.detailError = errorMessage(e);
    }
  }

  private async loadFindings(docId: string, generation: number) {
    this.detailFindingsStatus = "loading";
    try {
      const res = await api.proposals({ status: "all", limit: 200, facets: true, docId });
      if (generation !== this.gen) return;
      this.detailFindings = res?.proposals ?? [];
      this.detailFindingsStatus = "loaded";
    } catch {
      if (generation !== this.gen) return;
      this.detailFindings = [];
      this.detailFindingsStatus = "error";
    }
  }

  closeDetail() {
    this.gen++;
    this.detailId = null;
    this.highlight = null;
    this.removal = null;
  }

  // ---- removal (two clicks; the second names what it destroys) ----------------------------------

  async previewRemoval(docId: string) {
    this.removal = { docId, status: "loading", preview: null, error: null };
    try {
      const preview = await api.removalPreview(docId);
      if (this.removal?.docId !== docId) return;
      this.removal = { docId, status: "loaded", preview, error: null };
    } catch (e) {
      if (this.removal?.docId !== docId) return;
      this.removal = { docId, status: "error", preview: null, error: errorMessage(e) };
    }
  }

  cancelRemoval() {
    // s2: while the engine is removing it, Escape or a click outside must not dismiss the dialog (a failure would re-open it)
    if (this.removal?.status === "removing") return;
    this.removal = null;
  }

  async confirmRemoval(): Promise<boolean> {
    const r = this.removal;
    if (!r) return false;
    // s2: the preview failed: the red button asks for it again
    if (r.status === "error" && !r.preview) {
      await this.previewRemoval(r.docId);
      return false;
    }
    // s2: the removal itself failed: the button tries again (the preview is still there)
    if (r.status !== "loaded" && !(r.status === "error" && r.preview)) return false;
    this.removal = { ...r, status: "removing" };
    try {
      await api.forget(r.docId, true);
      this.removal = null;
      if (this.detailId === r.docId) this.closeDetail();
      this.docs = this.docs.filter((d) => d.doc_id !== r.docId);
      bus.emit(EVENTS.DOCUMENTS_CHANGED);
      bus.emit(EVENTS.GRAPH_CHANGED);
      bus.emit(EVENTS.PROPOSALS_CHANGED);
      return true;
    } catch (e) {
      // Cancel in the system dialog Rust shows before a removal: back to the preview, no error.
      this.removal = isCancelled(e) ? { ...r, status: "loaded", error: null } : { ...r, status: "error", error: errorMessage(e) };
      return false;
    }
  }

  // ---- the agent handoff ------------------------------------------------------------------------

  openHandoff(docId: string | null, mode: HandoffMode) {
    this.handoff = { docId, mode, autoMode: mode, purpose: "", status: "ready", error: null, launched: null, notice: null, recordError: null, prompt: null, promptFor: null, promptStatus: "idle" };
  }

  closeHandoff() {
    this.handoff = null;
  }

  setHandoffMode(mode: HandoffMode) {
    const h = this.handoff;
    if (!h || h.mode === mode) return;
    this.handoff = { ...h, mode, prompt: null, promptFor: null, promptStatus: "idle", error: null };
  }

  setPurpose(p: string) {
    if (this.handoff) this.handoff.purpose = p;
  }

  private async fetchPrompt(): Promise<string> {
    const h = this.handoff!;
    const res = await api.extractionPrompt(h.docId, h.mode, h.purpose);
    if (!res?.prompt) throw new Error("the engine returned an empty prompt");
    return res.prompt;
  }

  private promptFailure(e: unknown): string {
    if (errorReason(e) === "unknown_document") {
      return "This document is not in this project any more — it may have been removed, or the project switched.";
    }
    return "CanonGraph could not build the prompt — " + errorMessage(e);
  }

  async showPrompt() {
    const h = this.handoff;
    if (!h || h.promptStatus === "loading") return;
    this.handoff = { ...h, promptStatus: "loading", error: null };
    try {
      const prompt = await this.fetchPrompt();
      if (this.handoff) this.handoff = { ...this.handoff, prompt, promptFor: this.handoff.mode, promptStatus: "loaded" };
    } catch (e) {
      if (this.handoff) this.handoff = { ...this.handoff, promptStatus: "error", error: this.promptFailure(e) };
    }
  }

  /** The connection state of each client, read from /clients/connect; null until read. */
  connectRows = $state<ConnectRow[] | null>(null);

  async loadConnect() {
    try {
      const st = await clientsConnect.status();
      this.connectRows = Array.isArray(st?.clients) ? st.clients : [];
    } catch {
      this.connectRows = [];
    }
  }

  /** Open Claude Desktop / Codex Desktop on a new chat with the SAME prompt the terminal route
   * uses. Not recorded as "asked": nobody has verified that these apps SEND the prompt rather than
   * only fill the box, so recording an ask would claim more than we know. */
  async openDesktop(agent: import("../types").AgentRow) {
    const h = this.handoff;
    if (!h || h.status === "launching" || !isDesktopAgent(agent.id) || desktopAgentState(agent, this.connectRows).kind !== "ready") return;
    this.handoff = { ...h, status: "launching", error: null, launched: null, notice: null, recordError: null };
    let prompt: string;
    try {
      prompt = await this.fetchPrompt();
    } catch (e) {
      if (this.handoff) this.handoff = { ...this.handoff, status: "ready", error: this.promptFailure(e) };
      return;
    }
    const name = agent.name || agent.id;
    try {
      const r = await shell.openDesktopAgent({ agent: agent.id, prompt });
      if (this.handoff) {
        const showPrompt = !r.copied ? { prompt, promptFor: this.handoff.mode, promptStatus: "loaded" as const } : {};
        this.handoff = { ...this.handoff, ...showPrompt, status: "launched", launched: name, notice: desktopOpenNotice(name, r) };
      }
    } catch (e) {
      if (this.handoff) {
        this.handoff = { ...this.handoff, status: "ready", error: launchFailureText(launchRefusal(e), name), prompt, promptFor: this.handoff.mode, promptStatus: "loaded" };
      }
    }
  }

  /** Launch, THEN record: recording first would leave "asked Claude Code at 21:47" about a launch
   * that failed. A failed launch hands over the prompt instead, so it is a detour, not a dead end. */
  async launch(agent: import("../types").AgentRow) {
    const h = this.handoff;
    if (!h || h.status === "launching" || agentBlockedReason(agent)) return;
    this.handoff = { ...h, status: "launching", error: null, launched: null, notice: null, recordError: null };
    let prompt: string;
    try {
      prompt = await this.fetchPrompt();
    } catch (e) {
      if (this.handoff) this.handoff = { ...this.handoff, status: "ready", error: this.promptFailure(e) };
      return;
    }
    try {
      await shell.launchAgent({ agent: agent.id, program: agent.cli_path!, workingDirectory: agentWorkingDirectory(agent)!, prompt });
    } catch (e) {
      if (this.handoff) {
        this.handoff = { ...this.handoff, status: "ready", error: launchFailureText(launchRefusal(e), agent.name), prompt, promptFor: this.handoff.mode, promptStatus: "loaded" };
      }
      return;
    }
    if (this.handoff) this.handoff = { ...this.handoff, status: "launched", launched: agent.name || agent.id, notice: null };
    if (h.docId) {
      try {
        await api.requestExtraction(h.docId, agent.id);
        bus.emit(EVENTS.DOCUMENTS_CHANGED);
      } catch (e) {
        if (this.handoff) this.handoff = { ...this.handoff, recordError: errorMessage(e) };
      }
    }
  }
}

export const library = new LibraryStore();
bus.on(EVENTS.MEMORY_SWITCHED, () => {
  library.invalidate();
  return library.load();
});
// cg115: a file finishing is announced three ways at once and an import finishes many files — one
// refresh after the burst (Ask and Activity read these rows too, so they count as "open")
const libraryOpen = () => ["library", "ask", "activity"].includes(ui.route.screen);
bus.on(EVENTS.DOCUMENTS_CHANGED, (d) => refreshOn("library", () => library.load(), windowFor(libraryOpen()), d));
// cg34: one refresh after a burst of decisions, not one per decision
bus.on(EVENTS.PROPOSALS_CHANGED, () => quiet("library", () => library.load(), windowFor(libraryOpen())));
