// cg171 — the Overview's store. Reads the engine's saved overview (never computed on a request),
// merges the app's default tabs with the person's layout, and keeps every edit (layout, pin, a
// correction, a question, an analysis) as a stored action with an undo where the design asks for one.
// Busy engine (cg151): an overview on screen stays with a quiet note; an empty screen waits calmly.

import { call } from "../api";
import { clearPoll, pollInterval } from "../visibleTimer";
import { bus, EVENTS } from "../bus";
import { failureOf, isUpdating, NOTE_STILL, QuietRetry } from "../calm";
import { errorMessage, parseCallError } from "../errors";
import { briefingStore } from "./briefing.svelte";
import { visibleBriefing, earlierText } from "../briefing";
import { conflictsShown } from "../features";
import { ui } from "./ui.svelte";
import { DEFAULT_TAB_DEFS, factIdsOf, hasContent, type Analysis, type AnswerShape, type BuiltinKey, type DateSuggestion, type Fact, type KeyDate, type Overview, type Proposal, type RowTable, type SavedLayout, type Statement, type WrongPreview, type WrongReason } from "../overview";
import * as L from "../overviewLayout";
import { accountDefaultTabs, isAccountPage } from "../account";
import { changeBlocked, changeSleep, CHANGE_DONE, CHANGE_FAILED, CHANGE_POLL_MAX, CHANGE_POLL_MS, CHANGE_TOO_LONG, emptyChange, type ChangeAnswer } from "../overviewChange";

type Load = "idle" | "loading" | "loaded" | "error";

export const POLL_MS = 5000;

export const overviewApi = {
  get: () => call<Overview>("/api/v1/overview"),
  pin: (doc_id: string, pinned: boolean) => call<{ doc_id: string; pinned: boolean }>("/api/v1/overview/pin", { doc_id, pinned }),
  /** cg201: which company the project (`subject`) or one document (`doc_id`) is about */
  about: (body: { subject: { name: string; aliases?: string[] } | null } | { doc_id: string; about: "subject" | "other" | null; company?: string | null }) =>
    call<Record<string, unknown>>("/api/v1/overview/about", body),
  pnlSource: (doc_id: string | null, sheet?: string | null) => call<{ doc_id: string | null; sheet: string | null }>("/api/v1/overview/pnl-source", { doc_id, sheet: sheet ?? null }),
  dates: (body: Record<string, unknown>) => call<{ id: string; key_dates: KeyDate[]; date_suggestions: DateSuggestion[] }>("/api/v1/overview/dates", body),
  correct: (fact_id: string, value: string, note?: string) => call<{ fact: Fact }>("/api/v1/overview/correct", { fact_id, value, note }),
  sitesExclude: (doc_id: string, sheet: string, column: string, excluded: boolean) => call<{ excluded: boolean }>("/api/v1/overview/sites/exclude", { doc_id, sheet, column, excluded }),
  /** cg373: take back "Set up like your last project of this kind" (only what it carried; what the person set since stays) */
  undoCarried: () => call<{ undone: boolean }>("/api/v1/overview/carried/undo", {}),
  measureHide: (id: string, hidden: boolean) => call<{ id: string; hidden: boolean }>("/api/v1/overview/measures/hide", { id, hidden }),
  /** cg318: "Wrong" on a row: `preview` answers what the reason would also do and writes nothing */
  wrong: (body: { table: RowTable; row_id: string; reason: WrongReason; note?: string; preview?: boolean; expect?: WrongPreview }) => call<{ rid?: string; preview: WrongPreview }>("/api/v1/overview/wrong", body),
  wrongUndo: (rid: string) => call<{ rid: string }>("/api/v1/overview/wrong/undo", { rid }),
  undoCorrect: (fact_id: string) => call<{ fact: Fact | null }>("/api/v1/overview/correct/undo", { fact_id }),
  /** what the person did, as ops (never a snapshot of the page); `restore` is "Restore the default layout" */
  saveLayout: (ops: L.LayoutOp[]) => call<{ layout: SavedLayout | null }>("/api/v1/overview/layout", { ops }),
  restoreLayout: () => call<{ layout: SavedLayout | null }>("/api/v1/overview/layout", { restore: true }),
  ask: (block_id: string, question: string, shape: AnswerShape, tab?: string) => call<{ answer: unknown }>("/api/v1/overview/questions", { block_id, question, shape, tab }),
  undoDecision: (id: string) => call<{ conflict_id: string; undone: number }>("/api/v1/conflicts/undo", { id }),
  analyse: () => call<{ analysis: Analysis }>("/api/v1/overview/analyses", { kind: "ai-opportunities" }),
  analysisAct: (id: string, act: "keep" | "discard" | "edit", points?: Analysis["points"]) => {
    const i = encodeURIComponent(id);
    if (act === "keep") return call<{ analysis: Analysis | null }>(`/api/v1/overview/analyses/${i}/keep`, {});
    if (act === "discard") return call<{ analysis: Analysis | null }>(`/api/v1/overview/analyses/${i}/drop`, {});
    return call<{ analysis: Analysis | null }>(`/api/v1/overview/analyses/${i}/edit`, { points });
  },
  /** cg297: re-reading's notes: withdraw a statement, take back one change or a whole run */
  notRight: (id: string) => call<{ withdrawn: boolean }>("/api/v1/rereading/not-right", { id }),
  undoChange: (change: string) => call<{ undone: number }>("/api/v1/rereading/undo", { change }),
  undoRun: (run: string) => call<{ undone: number }>("/api/v1/rereading/undo", { run }),
  /** cg309: "Change this page": one sentence in; a waiting proposal out (the card appears on the next read) */
  /** cg313: step one answers at once ({state: "waiting"}); step two asks for the answer by the token */
  change: (request: string, token: string) => call<ChangeAnswer>("/api/v1/overview/change", { request, token }),
  pollChange: (token: string) => call<ChangeAnswer>(`/api/v1/overview/change?token=${encodeURIComponent(token)}`),
  cancelChange: (token: string) => call<{ cancelled: boolean }>("/api/v1/overview/change/cancel", { token }),
  /** cg313: Continue under the box's own disclosure (the version the person was shown) */
  agreeChange: (version: string) => call<{ agreed: boolean }>("/api/v1/overview/change/agree", { version }),
  /** cg328: take back an addition an AI app saved without asking; the person's switch for it */
  directUndo: (pid: string) => call<{ undone: boolean; removed: number; kept: number }>(`/api/v1/overview/direct/${encodeURIComponent(pid)}/undo`, {}),
  directGet: () => call<import("../direct").DirectSettings>("/api/v1/overview/direct"),
  directSet: (body: { all?: "ask" | "checked"; project?: "ask" | "checked" | null; daily?: number; switch?: "session" | "always" | "never" }) => call<import("../direct").DirectSettings>("/api/v1/overview/direct", body),
  answerProposal: (id: string | number, act: "approve" | "decline") =>
    act === "approve" ? call<{ applied: boolean }>(`/api/v1/overview/proposals/${id}/approve`, {}) : call<{ applied: boolean }>(`/api/v1/overview/proposals/${id}/decline`, {}),
};

export class OverviewStore {
  data = $state<Overview | null>(null);
  status = $state<Load>("idle");
  waiting = $state(false);
  note = $state<string | null>(null);
  error = $state<string | null>(null);
  /** the person's saved layout (what they see right now; saved in the background) */
  layout = $state<SavedLayout | null>(null);
  tabId = $state<string>("glance");
  editing = $state(false);
  /** the open "Add to this page" chooser, on this tab */
  chooser = $state(false);
  /** cg324: what the chooser opens on (the strip's "Written section", "Table", "Diagram") */
  chooserPreset = $state<"text" | "table" | "diagram" | null>(null);
  /** cg324: open the chooser on this tab, on one kind */
  openChooser(preset: "text" | "table" | "diagram" | null = null) {
    this.chooserPreset = preset;
    this.editing = true;
    this.chooser = true;
  }
  /** the fact whose source popover is open */
  actionError = $state<string | null>(null);
  /** the asked-for analysis is being written */
  analysing = $state(false);
  /** the last correction, for Undo */
  corrected = $state<{ fact: string; text: string } | null>(null);
  /** cg201: a change to which company something is about is being applied behind ("Updating…") */
  aboutPending = $state(false);
  answering = $state<(string | number)[]>([]);
  /** cg309: the "Change this page" box */
  change = $state(emptyChange());
  private changeSeq = 0;
  /** cg311: names the request, so a Cancel that reaches the engine before the request still stops it */
  private changeToken = "";
  private retry = new QuietRetry(() => this.load());
  private poll: ReturnType<typeof setInterval> | null = null;
  private wired = false;
  /** cg180: the 5 s poll belongs to the screen; off it nothing is asked */
  private onScreen = true;
  private seq = 0;

  /** the app's default tabs for what the documents state now */
  get defaults(): L.Tab[] {
    const o = this.data;
    if (!o) return [];
    const newSince = briefingStore.count > 0 || (conflictsShown() ? !!briefingStore.shown?.earlier : !!earlierText(visibleBriefing(briefingStore.shown)?.earlier ?? null));
    const hasAnalysis = o.analyses.length > 0 || !!(this.layout?.tabs ?? []).some((t) => t.blocks.some((b) => b.kind === "analysis"));
    const has = (k: BuiltinKey) => hasContent(k, o, { newSince, hasAnalysis });
    // cg375: a client account is drawn from the engine's own five tabs (At a glance, People, Portfolio companies, Opportunities, Work)
    const base = isAccountPage(o.header, o.page) ? accountDefaultTabs(o.page!, (k) => has(k as BuiltinKey)) : L.defaultTabs(DEFAULT_TAB_DEFS, has);
    // cg324: the Panels screen is part of the Overview: saved panels that are on no tab are blocks of the app's own
    // "Panels" tab (the engine says which; it is there only while there is one)
    const un = o.unplaced_panels ?? [];
    if (!un.length) return base;
    const panels: L.Tab = { id: "panels", title: "Panels", defaultTitle: "Panels", builtin: true, hidden: false,
      blocks: un.map((p): L.Block => ({ id: `b:panel:${p.name}`, kind: "panel", panel: p.name, width: "full", hidden: false })) };
    return [...base, panels];
  }
  /** cg324: the id of the written section or diagram whose editor is open (a new one opens at once) */
  openEditor = $state<string | null>(null);
  /** cg324: the engine's own reading of a written section or diagram block: the content with each citation's document
   *  name, "as of", the documents cited that changed since, the citations lost to a forgotten document */
  dataOf<C>(id: string): import("../workspace").ContentData<C> | null {
    for (const t of this.data?.page?.tabs ?? []) {
      const b = t.blocks.find((x) => x.id === id);
      if (b?.data) return b.data as import("../workspace").ContentData<C>;
    }
    return null;
  }
  /** cg328: the mark of a block an AI app added without asking (and nobody has edited since), or null */
  directOf(id: string): import("../direct").DirectMark | null {
    for (const t of this.data?.page?.tabs ?? []) {
      const b = t.blocks.find((x) => x.id === id);
      if (b?.direct) return b.direct;
    }
    return null;
  }
  /** cg328: Undo on the mark: removes exactly what the app added; the page is read again */
  async undoDirect(pid: string): Promise<void> {
    try {
      await overviewApi.directUndo(pid);
      ui.toast("ok", "Taken back", "What the AI app added is removed from the page.");
    } catch (e) {
      ui.toast("danger", "That did not go through", errorMessage(e));
    }
    await this.load();
  }
  /** cg324: save the content of a written section or diagram. The engine checks it (caps, citations, quotes) and its
   *  one-sentence refusal comes back as the rejection, so the editor can show it and keep what was typed. */
  async saveContent(id: string, content: unknown): Promise<void> {
    await overviewApi.saveLayout([{ op: "block_edit", block: id, content }]);
    await this.load();
  }
  /** cg324: add a written section or a diagram to a tab and open its editor. */
  addContent(tab: string, kind: "text" | "diagram", content: unknown): string {
    const r = L.addBlock(this.tabs, tab, { kind, content, by: "you" });
    this.edit(r.tabs);
    this.chooser = false;
    this.openEditor = r.id;
    return r.id;
  }
  /** what the screen draws */
  get tabs(): L.Tab[] {
    const t = L.resolveLayout(this.defaults, this.layout);
    // an analysis the engine holds that no block shows yet (written from another place) lands on At a glance
    const lost = (this.data?.analyses ?? []).filter((a) => !t.some((x) => x.blocks.some((b) => b.analysis === a.id)));
    if (!lost.length || !t.length) return t;
    const home = t.findIndex((x) => x.id === "glance") >= 0 ? t.findIndex((x) => x.id === "glance") : 0;
    return t.map((x, i) => (i === home ? { ...x, blocks: [...x.blocks, ...lost.map((a): L.Block => ({ id: `a:${a.id}`, kind: "analysis", analysis: a.id, width: "full", hidden: false }))] } : x));
  }
  get shownTabs(): L.Tab[] {
    return L.shownTabs(this.tabs, this.editing);
  }
  get tab(): L.Tab | null {
    const t = this.shownTabs;
    return t.find((x) => x.id === this.tabId) ?? t[0] ?? null;
  }
  get isDefault(): boolean {
    return this.layout === null;
  }

  /** the Overview screen is shown: reads (and the poll, while the engine says it is working) are on */
  start() {
    this.onScreen = true;
    if (this.wired) return;
    this.wired = true;
    bus.on(EVENTS.MEMORY_SWITCHED, () => {
      this.stopPoll();
      this.data = null;
      this.layout = null;
      this.tabId = "glance";
      this.editing = false;
      return this.onScreen ? this.load() : undefined;
    });
    bus.on(EVENTS.IMPORT_FINISHED, () => (this.onScreen ? this.load() : undefined));
    void this.load();
  }

  /** the screen was left: no poll, no retry; a read in flight still lands but starts nothing. The
   *  next `start()` + `load()` on return asks again and polls only while the engine is still working. */
  stop() {
    this.onScreen = false;
    if (this.change.state === "working") void this.cancelChange();     // cg313: leaving ends the asking and stops the request
    this.stopPoll();
    this.retry.cancel();
  }

  private stopPoll() {
    if (this.poll) {
      clearPoll(this.poll);
      this.poll = null;
    }
  }

  async load() {
    const my = ++this.seq;
    this.status = this.data ? "loaded" : "loading";
    try {
      const o = await overviewApi.get();
      if (my !== this.seq) return;
      this.error = null;
      this.waiting = false;
      this.retry.reset();
      // an edit the person made while this read was out wins until the engine has it
      this.data = o;
      if (!this.saving) this.layout = o.layout;
      this.note = isUpdating(o) ? "Showing the overview saved earlier — CanonGraph is working through your files" : null;
      if (!isUpdating(o)) this.aboutPending = false;
      this.status = "loaded";
      this.schedulePoll(o);
    } catch (e) {
      if (my !== this.seq) return;
      const how = failureOf(e, !!this.data);
      if (how === "keep") {
        this.note = NOTE_STILL;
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
  /** layout saves in flight: a read that lands meanwhile must not undo the person's edit */
  private saving = 0;

  private schedulePoll(o: Overview) {
    const live = o.header.state === "building" || this.aboutPending || isUpdating(o) || Object.values(o.answers).some((a) => a.state === "asked" || a.state === "working") || o.analyses.some((a) => a.state === "working");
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

  setTab(id: string) {
    this.tabId = id;
    this.chooser = false;
  }

  // ── the person's layout ────────────────────────────────────────────────────────────────────
  /** apply an edit to the tabs: shown at once, stored in the background */
  edit(next: L.Tab[]) {
    const ops = L.diffOps(this.tabs, next);
    const saved = L.toSaved(next, this.layout);
    const before = this.layout;
    this.layout = saved;
    if (!ops.length) return;
    this.saving++;
    void overviewApi.saveLayout(ops).catch((e) => {
      this.layout = before;
      ui.toast("danger", "Could not save the page", errorMessage(e));
    }).finally(() => {
      this.saving--;
      if (!this.saving) void this.load();     // take the engine's own page back (it is the truth)
    });
  }

  restoreDefault() {
    const before = this.layout;
    this.layout = null;
    this.saving++;
    this.chooser = false;
    this.tabId = "glance";
    void overviewApi.restoreLayout().catch((e) => {
      this.layout = before;
      ui.toast("danger", "Could not restore the layout", errorMessage(e));
    }).finally(() => {
      this.saving--;
      if (!this.saving) void this.load();
    });
  }

  renameTab = (id: string, title: string) => this.edit(L.renameTab(this.tabs, id, title));
  hideTab(id: string) {
    const rest = this.shownTabs.filter((t) => t.id !== id);
    this.edit(L.hideTab(this.tabs, id));
    if (this.tabId === id) this.tabId = rest[0]?.id ?? "glance";
  }
  showTab = (id: string) => this.edit(L.showTab(this.tabs, id));
  moveTab = (id: string, d: -1 | 1) => this.edit(L.moveTab(this.tabs, id, d));
  placeTab = (id: string, before: string) => this.edit(L.placeTab(this.tabs, id, before));
  addTab(title: string) {
    const r = L.addTab(this.tabs, title);
    this.edit(r.tabs);
    this.tabId = r.id;
  }
  removeTab(id: string) {
    const rest = this.shownTabs.filter((t) => t.id !== id);
    this.edit(L.removeTab(this.tabs, id));
    if (this.tabId === id) this.tabId = rest[0]?.id ?? "glance";
  }
  moveBlock = (tab: string, id: string, d: -1 | 1) => this.edit(L.moveBlock(this.tabs, tab, id, d));
  placeBlock = (tab: string, id: string, before: string) => this.edit(L.placeBlock(this.tabs, tab, id, before));
  setWidth = (tab: string, id: string, w: "full" | "half") => this.edit(L.setWidth(this.tabs, tab, id, w));
  hideBlock = (tab: string, id: string) => this.edit(L.hideBlock(this.tabs, tab, id));
  showBlock = (tab: string, id: string) => this.edit(L.showBlock(this.tabs, tab, id));
  removeBlock = (tab: string, id: string) => this.edit(L.removeBlock(this.tabs, tab, id));
  editBlock = (tab: string, id: string, patch: Parameters<typeof L.editBlock>[3]) => this.edit(L.editBlock(this.tabs, tab, id, patch));

  /** Add a block to a tab; a question is also asked of the engine at once. */
  addBlock(tab: string, block: Parameters<typeof L.addBlock>[2]): string {
    const r = L.addBlock(this.tabs, tab, block);
    this.edit(r.tabs);
    this.chooser = false;
    if (block.kind === "question" && block.question) {
      void overviewApi.ask(r.id, block.question, block.shape ?? "value", tab).then(() => this.load()).catch((e) => ui.toast("danger", "Could not ask that", errorMessage(e)));
    }
    return r.id;
  }

  /** a question block whose text changed is asked again */
  reask(tab: string, id: string, question: string, shape: AnswerShape) {
    this.editBlock(tab, id, { question, shape });
    void overviewApi.ask(id, question, shape, tab).then(() => this.load()).catch((e) => ui.toast("danger", "Could not ask that", errorMessage(e)));
  }

  // ── facts and documents ────────────────────────────────────────────────────────────────────
  async pin(doc_id: string, pinned: boolean) {
    const o = this.data;
    if (!o) return;
    this.data = { ...o, key_documents: o.key_documents.map((d) => (d.doc_id === doc_id ? { ...d, pinned } : d)) };
    try {
      await overviewApi.pin(doc_id, pinned);
      void this.load();
    } catch (e) {
      this.data = o;
      ui.toast("danger", pinned ? "Could not pin that document" : "Could not unpin that document", errorMessage(e));
    }
  }

  /** cg201: the person names the company the project is about (null: use the documents' answer). Returns the engine's sentence when it refuses, else null. */
  async setSubject(subject: { name: string; aliases?: string[] } | null): Promise<string | null> {
    return this.aboutChange({ subject });
  }
  /** cg201: "This is about <subject>" (about "subject") or "About another company" (about "other", with its name); null goes back to the documents' answer */
  async markAbout(doc_id: string, about: "subject" | "other" | null, company?: string | null): Promise<string | null> {
    return this.aboutChange({ doc_id, about, company: company ?? null });
  }
  private async aboutChange(body: Parameters<typeof overviewApi.about>[0]): Promise<string | null> {
    this.aboutPending = true;
    try {
      await overviewApi.about(body);
      void this.load();
      return null;
    } catch (e) {
      this.aboutPending = false;
      const msg = errorMessage(e);
      ui.toast("danger", "Could not change that", msg);
      return msg;
    }
  }

  /** "not one of our locations": leave a table column out of the Locations (or take it back); the engine reads the tables again behind */
  async excludeColumn(c: { doc_id: string; sheet: string; column: string }, excluded: boolean) {
    try {
      await overviewApi.sitesExclude(c.doc_id, c.sheet, c.column, excluded);
      ui.toast("info", excluded ? "Column left out" : "Column back in", "The locations are read again in a moment.");
      void this.load();
    } catch (e) {
      ui.toast("danger", "Could not change that", errorMessage(e));
    }
  }

  /** cg318: what a reason would also do to the page, before anything is written */
  async wrongPreview(table: RowTable, row_id: string, reason: WrongReason, note?: string): Promise<WrongPreview | null> {
    try {
      return (await overviewApi.wrong({ table, row_id, reason, note, preview: true })).preview;
    } catch (e) {
      ui.toast("danger", "Could not check that", errorMessage(e));
      return null;
    }
  }

  /** cg318: "Wrong" on a row: the row leaves the page at once and stays out across rebuilds */
  async markWrong(table: RowTable, row_id: string, reason: WrongReason, note?: string, expect?: WrongPreview): Promise<boolean> {
    try {
      // cg319: what the person was shown goes with it; the engine refuses if the effects changed meanwhile
      await overviewApi.wrong({ table, row_id, reason, note, expect });
      ui.toast("info", "Row removed", "It is listed under Rows you removed, with an Undo.");
      void this.load();
      return true;
    } catch (e) {
      ui.toast("danger", "Could not remove that row", errorMessage(e));
      return false;
    }
  }

  /** cg318 B: "3 rows rest on one source" filters the tables to those rows */
  oneSourceOnly = $state(false);
  toggleOneSource() {
    this.oneSourceOnly = !this.oneSourceOnly;
  }

  /** cg319: the rules being undone now: a second Undo of one sends nothing */
  undoingWrong = $state<string[]>([]);
  async undoWrong(rid: string) {
    if (this.undoingWrong.includes(rid)) return;
    this.undoingWrong = [...this.undoingWrong, rid];
    try {
      await overviewApi.wrongUndo(rid);
      ui.toast("info", "Row back", "What that removed is back on the page.");
      void this.load();
    } catch (e) {
      ui.toast("danger", "Could not undo that", errorMessage(e));
    } finally {
      this.undoingWrong = this.undoingWrong.filter((x) => x !== rid);
    }
  }

  /** cg373: "Undo" on the "Set up like your last project of this kind" line; the page is read again either way */
  async undoCarried() {
    try {
      await overviewApi.undoCarried();
      this.tabId = "glance";
    } catch (e) {
      ui.toast("danger", "Could not undo that", errorMessage(e));
    }
    await this.load();
  }

  /** "not a key measure": leave a row of the key measures out (or bring it back); it stays out across rebuilds */
  async hideMeasure(id: string, hidden: boolean) {
    try {
      await overviewApi.measureHide(id, hidden);
      ui.toast("info", hidden ? "Measure left out" : "Measure back", hidden ? "You can bring it back under the table." : "It is in the table again.");
      void this.load();
    } catch (e) {
      ui.toast("danger", "Could not change that", errorMessage(e));
    }
  }

  // ── the timeline (cg188): the person's dates; what the documents state is only offered ────────
  /** Run one change to the timeline. The page shows it at once; when the engine refuses, the page goes back and says why (the engine's sentence). Returns that sentence, or null when it was saved. */
  private async dateChange(body: Record<string, unknown>, show: (o: Overview) => Overview): Promise<string | null> {
    const before = this.data;
    if (!before) return "The overview is not loaded yet.";
    this.data = show(before);
    try {
      const r = await overviewApi.dates(body);
      if (this.data) this.data = { ...this.data, key_dates: r.key_dates, date_suggestions: r.date_suggestions };
      return null;
    } catch (e) {
      this.data = before;
      const msg = errorMessage(e);
      ui.toast("danger", "Could not change the timeline", msg);
      return msg;
    }
  }

  addDate(d: { date: string; label: string; note?: string }) {
    return this.dateChange({ action: "add", ...d }, (o) => o);
  }
  editDate(id: string, changes: { date?: string; label?: string; note?: string | null }) {
    return this.dateChange({ action: "edit", id, ...changes }, (o) => ({ ...o, key_dates: o.key_dates.map((k) => (k.id === id ? { ...k, ...changes, note: changes.note ?? (changes.note === null ? "" : k.note) } as KeyDate : k)) }));
  }
  removeDate(id: string) {
    return this.dateChange({ action: "remove", id }, (o) => ({ ...o, key_dates: o.key_dates.filter((k) => k.id !== id) }));
  }
  /** take a suggestion onto the timeline: it leaves the list at once and appears among the person's dates */
  acceptDate(s: DateSuggestion) {
    return this.dateChange({ action: "accept", sid: s.sid }, (o) => ({
      ...o,
      date_suggestions: (o.date_suggestions ?? []).filter((x) => x.sid !== s.sid),
      key_dates: [...o.key_dates, { id: `pending:${s.sid}`, date: s.date, label: s.label, note: "", by: "accepted", precision: s.date.length === 4 ? "year" : s.date.length === 7 ? "month" : "day", state: "upcoming", source: s.source } as KeyDate],
    }));
  }
  dismissDate(s: DateSuggestion) {
    return this.dateChange({ action: "dismiss", sid: s.sid }, (o) => ({ ...o, date_suggestions: (o.date_suggestions ?? []).filter((x) => x.sid !== s.sid) }));
  }

  /** choose which statement the Financials P&L is read from (null: automatic); the engine reads it again behind */
  async setPnlSource(doc_id: string | null, sheet: string | null = null) {
    try {
      await overviewApi.pnlSource(doc_id, sheet);
      void this.load();
    } catch (e) {
      ui.toast("danger", "Could not change the statement", errorMessage(e));
    }
  }

  async correct(f: Fact, value: string, note?: string): Promise<boolean> {
    const v = value.trim();
    if (!v) return false;
    try {
      await overviewApi.correct(f.id, v, note);
      this.corrected = { fact: f.id, text: v };
      await this.load();
      return true;
    } catch (e) {
      this.actionError = errorMessage(e);
      ui.toast("danger", "Could not save the correction", errorMessage(e));
      return false;
    }
  }

  async undoCorrection(id: string) {
    try {
      await overviewApi.undoCorrect(id);
      if (this.corrected?.fact === id) this.corrected = null;
      await this.load();
    } catch (e) {
      ui.toast("danger", "Could not undo", errorMessage(e));
    }
  }

  // ── an analysis, on request ────────────────────────────────────────────────────────────────
  async writeAnalysis() {
    if (this.analysing) return;
    this.analysing = true;
    try {
      const r = await overviewApi.analyse();
      const tab = this.tabs.find((t) => t.id === "glance") ?? this.tabs[0];
      if (tab && !this.tabs.some((t) => t.blocks.some((b) => b.analysis === r.analysis.id))) this.addBlock(tab.id, { kind: "analysis", analysis: r.analysis.id });
      await this.load();
    } catch (e) {
      ui.toast("danger", "Could not write the analysis", errorMessage(e));
    } finally {
      this.analysing = false;
    }
  }

  async analysisAct(a: Analysis, act: "keep" | "discard" | "edit", points?: Analysis["points"]) {
    try {
      await overviewApi.analysisAct(a.id, act, points);
      if (act === "discard") {
        const t = this.tabs.find((x) => x.blocks.some((b) => b.analysis === a.id));
        const b = t?.blocks.find((x) => x.analysis === a.id);
        if (t && b) this.removeBlock(t.id, b.id);
      }
      await this.load();
    } catch (e) {
      ui.toast("danger", "Could not do that", errorMessage(e));
    }
  }

  // ── a change an AI app proposed ────────────────────────────────────────────────────────────
  async undoDecision(id: string) {
    try {
      await overviewApi.undoDecision(id);
      await this.load();
    } catch (e) {
      ui.toast("danger", "Could not undo that decision", errorMessage(e));
    }
  }

  openChange() {
    this.editing = false;
    this.chooser = false;
    this.change = { ...this.change, open: true, error: null };
  }

  closeChange() {
    if (this.change.state === "working") void this.cancelChange();
    this.change = emptyChange();
  }

  /** the box's Send: checks what the page can, sends ONE sentence, and takes the drafted card back */
  async submitChange() {
    if (this.change.state === "working") return;
    const text = this.change.text.replace(/\s+/g, " ").trim();
    const blocked = changeBlocked(text, this.data?.header.reading);
    if (blocked) {
      this.change = { ...this.change, error: blocked };
      return;
    }
    const ag = this.data?.header.change_agreement;
    if (ag?.needs_agreement && !this.change.agreeing) {      // cg313: the disclosure first; nothing is sent yet
      this.change = { ...this.change, agreeing: true, error: null };
      return;
    }
    const seq = ++this.changeSeq;
    const token = (this.changeToken = `ch-${Date.now().toString(36)}-${seq}-${globalThis.crypto?.randomUUID?.() ?? Math.random().toString(36).slice(2, 10)}`);
    this.change = { ...this.change, state: "working", agreeing: false, error: null };     // cg314: the disclosure is done with once sending starts
    try {
      // cg313: step one answers at once with a token; the page then asks every 2 seconds until the engine has
      // an answer (a slow model is a wait, not a failure). Cancel, or leaving the page, ends the asking.
      let got = await overviewApi.change(text, token);
      let failures = 0;
      for (let n = 0; got.state === "waiting"; n++) {
        if (seq !== this.changeSeq) return;
        if (n >= CHANGE_POLL_MAX) throw new Error(CHANGE_TOO_LONG);
        await changeSleep(CHANGE_POLL_MS);
        if (seq !== this.changeSeq) return;
        try {
          got = await overviewApi.pollChange(token);
          failures = 0;
        } catch (e) {
          if (seq !== this.changeSeq) return;
          if (++failures >= 3 || parseCallError(e).status === 404) throw e;     // an unknown token, or the engine is not answering
        }
      }
      if (seq !== this.changeSeq) return;
      if (got.state === "refused") throw new Error(got.error || CHANGE_FAILED);
      if (got.state === "cancelled") {
        this.change = { ...this.change, state: "idle", error: null };
        return;
      }
      this.change = emptyChange();
      ui.toast("ok", "Change drafted", CHANGE_DONE);
      await this.load();
    } catch (e) {
      if (seq !== this.changeSeq) return;              // cancelled: the answer is dropped
      this.change = { ...this.change, state: "idle", error: errorMessage(e) };
    }
  }

  /** cg313: Continue under the disclosure: the engine records the agreement for the version shown, then the
   * sentence is sent. When it cannot be recorded nothing is sent and the engine's sentence is shown. */
  async continueChange() {
    const ag = this.data?.header.change_agreement;
    if (!ag || this.change.state === "working") return;
    try {
      await overviewApi.agreeChange(ag.version);
    } catch (e) {
      this.change = { ...this.change, error: errorMessage(e) };
      return;
    }
    if (this.data) this.data = { ...this.data, header: { ...this.data.header, change_agreement: { ...ag, needs_agreement: false } } };
    await this.submitChange();
  }

  /** cg313: Cancel under the disclosure: nothing was sent and nothing is recorded */
  declineChange() {
    this.change = { ...this.change, agreeing: false, error: null };
  }

  /** Cancel while waiting: the engine records and changes nothing when its answer arrives */
  async cancelChange() {
    this.changeSeq++;
    this.change = { ...this.change, state: "idle", error: null };
    try {
      await overviewApi.cancelChange(this.changeToken);
    } catch {
      /* nothing was waiting, or the engine is busy: either way nothing will change */
    }
  }

  async answerProposal(p: Proposal, act: "approve" | "decline") {
    if (this.answering.includes(p.id)) return;
    this.answering = [...this.answering, p.id];
    try {
      await overviewApi.answerProposal(p.id, act);
      if (act === "approve") {
        // the engine applied it to the page (it holds the layout); take its page back
        ui.toast("ok", "Change applied", p.summary);
      }
      if (this.data) this.data = { ...this.data, proposals: this.data.proposals.filter((x) => x.id !== p.id) };
      if (act === "approve") await this.load();
    } catch (e) {
      ui.toast("danger", "That did not go through", errorMessage(e));
    } finally {
      this.answering = this.answering.filter((x) => x !== p.id);
    }
  }

  /** cg297: "Not right" on a statement of the understanding; the next re-reading is told */
  async notRight(s: Statement) {
    try {
      await overviewApi.notRight(s.id);
      await this.load();
    } catch (e) {
      ui.toast("danger", "That did not go through", errorMessage(e));
    }
  }

  /** cg297: take back one change, or a whole run, of re-reading */
  async undoReread(what: { change: string } | { run: string }) {
    try {
      if ("change" in what) await overviewApi.undoChange(what.change);
      else await overviewApi.undoRun(what.run);
      await this.load();
    } catch (e) {
      ui.toast("danger", "Could not undo that", errorMessage(e));
    }
  }

  /** the tab that holds a fact (an analysis point jumps to it) */
  where(factId: string): { tab: L.Tab; block: L.Block } | null {
    const o = this.data;
    if (!o) return null;
    return L.tabOfFact(this.tabs, (b) => (b.kind === "builtin" && b.key ? factIdsOf(b.key, o) : b.kind === "question" ? [o.answers[b.id]?.value?.id ?? "", ...(o.answers[b.id]?.items ?? []).map((i) => i.id)] : []), factId);
  }
}

export const overviewStore = new OverviewStore();
