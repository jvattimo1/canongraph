// cg137 — the Panels screen's state: saved panels, the one open (run on open), and the proposals an
// AI app made that wait for the person. Refreshes on the app's existing change events (an AI app's
// write reaches the app through the changes poll as ACTIVITY_CHANGED), folded by `quiet`; there is
// no timer of its own.

import { bus, EVENTS } from "../bus";
import { refreshOn, windowFor } from "../quiet";
import { errorMessage, isCancelled, parseCallError } from "../errors";
import { templatesApi } from "../templates";
import { panelsApi, type ExportFormat, type PanelDetail, type PanelExport, type PanelProposal, type PanelRun, type PanelSummary } from "../panels";
import { ui } from "./ui.svelte";
import { usageEvent } from "../usageEvent";

type Load = "idle" | "loading" | "loaded" | "error";

export class PanelsStore {
  status = $state<Load>("idle");
  error = $state<string | null>(null);
  /** an older engine has no panels routes: the screen says so instead of erroring */
  supported = $state<boolean | null>(null);
  panels = $state<PanelSummary[]>([]);
  proposals = $state<PanelProposal[]>([]);

  selected = $state<string | null>(null);
  detail = $state<PanelDetail | null>(null);
  run = $state<PanelRun | null>(null);
  runStatus = $state<Load>("idle");
  runError = $state<string | null>(null);

  /** a proposal's preview, by id */
  previews = $state<Record<number, { status: Load; run: PanelRun | null; error: string | null }>>({});
  /** ids being approved / declined */
  answering = $state<number[]>([]);
  removing = $state(false);
  actionError = $state<string | null>(null);
  /** "Send to": a file is being written / the last one written (for the open panel) / why not */
  sending = $state(false);
  sent = $state<PanelExport | null>(null);
  sendError = $state<string | null>(null);

  private seq = 0;
  private runSeq = 0;
  private wired = false;

  async load() {
    const my = ++this.seq;
    if (this.status === "idle") this.status = "loading";
    try {
      const [l, p] = await Promise.all([panelsApi.list(), panelsApi.proposals()]);
      if (my !== this.seq) return;
      this.panels = l.panels ?? [];
      this.proposals = p.proposals ?? [];
      this.supported = true;
      this.status = "loaded";
      this.error = null;
      if (this.selected && !this.panels.some((x) => x.name === this.selected)) this.close();
    } catch (e) {
      if (my !== this.seq) return;
      if (parseCallError(e).status === 404) {
        this.supported = false;
        this.status = "loaded";
      } else {
        this.status = "error";
        this.error = errorMessage(e);
      }
    }
  }

  /** The screen is open: load once and listen for writes (once for the life of the app). */
  start() {
    void this.load();
    if (this.wired) return;
    this.wired = true;
    const again = (d?: unknown) => refreshOn("panels", () => this.load(), windowFor(ui.route.screen === "overview"), d);
    bus.on(EVENTS.DOCUMENTS_CHANGED, again);
    bus.on(EVENTS.ACTIVITY_CHANGED, again);
    bus.on(EVENTS.MEMORY_SWITCHED, () => {
      this.reset();
      void this.load();
    });
  }

  private reset() {
    this.panels = [];
    this.proposals = [];
    this.previews = {};
    this.status = "idle";
    this.close();
  }

  /** Open a panel: its definition, and a run (which is what the person came to see). */
  async open(name: string) {
    this.selected = name;
    usageEvent("panel_opened");
    this.actionError = null;
    this.sent = null;
    this.sendError = null;
    this.detail = this.panels.find((p) => p.name === name) ?? null;
    this.run = null;
    await this.refresh();
    const my = this.runSeq;
    try {
      const d = await panelsApi.show(name);
      if (my === this.runSeq && this.selected === name) this.detail = d;
    } catch {
      /* the list row already says what it can */
    }
  }

  /** Send the open panel to a file. The engine refuses a panel with problems; its sentence is shown. */
  async sendTo(name: string, format: ExportFormat): Promise<boolean> {
    if (this.sending) return false;
    this.sending = true;
    this.sendError = null;
    this.sent = null;
    try {
      const out = await panelsApi.exportTo(name, format);
      usageEvent("output_built");
      if (this.selected === name) this.sent = out;
      return true;
    } catch (e) {
      this.sendError = errorMessage(e);
      return false;
    } finally {
      this.sending = false;
    }
  }

  /** Open the saved file, or show it in Finder (the existing outputs route). */
  async openSent(reveal: boolean): Promise<void> {
    if (!this.sent) return;
    try {
      await templatesApi.open(this.sent.file, reveal);
    } catch (e) {
      this.sendError = errorMessage(e);
    }
  }

  /** Run the open panel again. */
  async refresh() {
    const name = this.selected;
    if (!name) return;
    const my = ++this.runSeq;
    this.runStatus = "loading";
    this.runError = null;
    try {
      const r = await panelsApi.run(name);
      if (my !== this.runSeq) return;
      this.run = r;
      this.runStatus = "loaded";
      // the run recorded itself: the list's state word may have moved
      void this.load();
    } catch (e) {
      if (my !== this.runSeq) return;
      this.runStatus = "error";
      this.runError = errorMessage(e);
    }
  }

  close() {
    this.selected = null;
    this.detail = null;
    this.run = null;
    this.runStatus = "idle";
    this.runSeq++;
  }

  /** Remove the open panel. The Rust shell asks first (native dialog); Cancel changes nothing. */
  async remove(name: string): Promise<boolean> {
    if (this.removing) return false;
    this.removing = true;
    this.actionError = null;
    try {
      await panelsApi.remove(name);
      if (this.selected === name) this.close();
      ui.toast("ok", "Panel removed", "Its saved script stays; your AI app can add the panel again if you ask.");
      await this.load();
      return true;
    } catch (e) {
      if (!isCancelled(e)) this.actionError = errorMessage(e);
      return false;
    } finally {
      this.removing = false;
    }
  }

  async preview(id: number) {
    this.previews = { ...this.previews, [id]: { status: "loading", run: null, error: null } };
    try {
      const run = await panelsApi.preview(id);
      this.previews = { ...this.previews, [id]: { status: "loaded", run, error: null } };
    } catch (e) {
      this.previews = { ...this.previews, [id]: { status: "error", run: null, error: errorMessage(e) } };
    }
  }

  closePreview(id: number) {
    const { [id]: _gone, ...rest } = this.previews;
    this.previews = rest;
  }

  /** Approve: the shell shows its native question first; Cancel leaves the proposal waiting. */
  async approve(p: PanelProposal): Promise<boolean> {
    if (this.answering.includes(p.id)) return false;
    this.answering = [...this.answering, p.id];
    this.actionError = null;
    try {
      await panelsApi.approve(p.id, p.title);
      this.closePreview(p.id);
      ui.toast("ok", "Panel added", p.title);
      bus.emit(EVENTS.ACTIVITY_CHANGED, { source: "panels", reason: "approved" });
      await this.load();
      return true;
    } catch (e) {
      if (!isCancelled(e)) {
        this.actionError = errorMessage(e);
        void this.load();
      }
      return false;
    } finally {
      this.answering = this.answering.filter((x) => x !== p.id);
    }
  }

  async decline(p: PanelProposal): Promise<boolean> {
    if (this.answering.includes(p.id)) return false;
    this.answering = [...this.answering, p.id];
    this.actionError = null;
    try {
      await panelsApi.decline(p.id);
      this.closePreview(p.id);
      await this.load();
      return true;
    } catch (e) {
      this.actionError = errorMessage(e);
      void this.load();
      return false;
    } finally {
      this.answering = this.answering.filter((x) => x !== p.id);
    }
  }
}

export const panelsStore = new PanelsStore();
