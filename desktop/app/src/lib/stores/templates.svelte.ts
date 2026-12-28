// cg70 — the Templates tab's state: the user's template library (per user, not per memory), the one
// template whose structure is open, and this memory's built outputs. Writes (add, samples, remove)
// go through the engine; outputs refresh on their own while the tab is open, because an agent
// builds them from outside the app.

import { bus, EVENTS } from "../bus";
import { clearPoll, pollInterval } from "../visibleTimer";
import { quiet, windowFor } from "../quiet";
import { errorMessage, parseCallError } from "../errors";
import {
  ADD_NO_ANSWER, ADD_WAIT_MS, addFailureText, refusedTypeText, sortOutputs, splitTemplatePaths, suggestName, templatesApi, withDeadline,
  type OutputRow, type OutputsResponse, type TemplateRow, type TemplateStructure, type TemplatesResponse,
} from "../templates";
import { baseName, plural } from "../format";
import { shell } from "../api";
import { ui } from "./ui.svelte";
import { importer } from "./importer.svelte";

type Load = "idle" | "loading" | "loaded" | "error";

/** One file the person asked to add: shown at once, with its state. */
export interface AddItem {
  id: number;
  path: string;
  name: string;
  state: "adding" | "added" | "failed";
  /** plain words, set when `state` is "failed" */
  reason: string | null;
}

export class TemplatesStore {
  status = $state<Load>("idle");
  error = $state<string | null>(null);
  /** an older engine has no templates routes: the tab says so instead of erroring */
  supported = $state<boolean | null>(null);
  templates = $state<TemplateRow[]>([]);
  accepts = $state<string[]>([]);
  sampleNames = $state<string[]>([]);
  samplesInstalled = $state<string[]>([]);

  selected = $state<string | null>(null);
  structure = $state<TemplateStructure | null>(null);
  structureStatus = $state<Load>("idle");
  structureError = $state<string | null>(null);

  outputsStatus = $state<Load>("idle");
  outputsError = $state<string | null>(null);
  outputs = $state<OutputRow[]>([]);
  staleCount = $state(0);

  addError = $state<string | null>(null);
  addNote = $state<string | null>(null);
  installingSamples = $state(false);
  /** the template waiting for a "Remove?" answer */
  confirmRemove = $state<string | null>(null);
  removing = $state(false);
  opening = $state<string | null>(null);

  private seq = 0;
  private structSeq = 0;
  private timer: ReturnType<typeof setInterval> | null = null;
  private wired = false;

  get samplesMissing(): string[] {
    return this.sampleNames.filter((n) => !this.samplesInstalled.includes(n));
  }

  private applyList(r: TemplatesResponse) {
    this.templates = r.templates ?? [];
    this.accepts = r.accepts ?? [];
    this.sampleNames = r.samples?.names ?? [];
    this.samplesInstalled = r.samples?.installed ?? [];
  }

  async load() {
    const my = ++this.seq;
    if (this.status === "idle") this.status = "loading";
    try {
      const r = await templatesApi.list();
      if (my !== this.seq) return;
      this.applyList(r);
      this.supported = true;
      this.status = "loaded";
      this.error = null;
      if (this.selected && !this.templates.some((t) => t.name === this.selected)) this.close();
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

  /** s2: bumped by every outputs read and every project switch; an older reply is dropped */
  private outSeq = 0;

  async loadOutputs() {
    const my = ++this.outSeq;
    if (this.outputsStatus === "idle") this.outputsStatus = "loading";
    try {
      const r: OutputsResponse = await templatesApi.outputs();
      if (my !== this.outSeq) return;
      this.outputs = sortOutputs(r.outputs ?? []);
      this.staleCount = r.stale ?? 0;
      this.outputsStatus = "loaded";
      this.outputsError = null;
    } catch (e) {
      if (my !== this.outSeq) return;
      if (parseCallError(e).status === 404) {
        this.outputs = [];
        this.outputsStatus = "loaded";
      } else {
        this.outputsStatus = "error";
        this.outputsError = errorMessage(e);
      }
    }
  }

  /** The screen is open: load, listen for writes, and re-read outputs now and then. */
  start() {
    void this.load();
    void this.loadOutputs();
    if (!this.wired) {
      this.wired = true;
      const again = () => quiet("outputs", () => this.loadOutputs(), windowFor(ui.route.screen === "templates"));
      bus.on(EVENTS.DOCUMENTS_CHANGED, again);
      bus.on(EVENTS.ACTIVITY_CHANGED, again);
      bus.on(EVENTS.MEMORY_SWITCHED, () => {
        this.outSeq++;
        this.outputs = [];
        this.outputsStatus = "idle";
        this.staleCount = 0;
        void this.loadOutputs();
      });
    }
    if (!this.timer) this.timer = pollInterval(() => void this.loadOutputs(), 15_000);
  }

  stop() {
    clearPoll(this.timer);
    this.timer = null;
  }

  /** Choose a sample. Its technical structure is read only when "Details" is opened (`open`). */
  pick(name: string) {
    if (this.selected === name) return;
    this.close();
    this.selected = name;
  }

  async open(name: string) {
    this.selected = name;
    const my = ++this.structSeq;
    this.structure = null;
    this.structureStatus = "loading";
    this.structureError = null;
    this.confirmRemove = null;
    try {
      const s = await templatesApi.show(name);
      if (my !== this.structSeq) return;
      this.structure = s;
      this.structureStatus = "loaded";
    } catch (e) {
      if (my !== this.structSeq) return;
      this.structureStatus = "error";
      this.structureError = errorMessage(e);
    }
  }

  close() {
    this.selected = null;
    this.structure = null;
    this.structureStatus = "idle";
    this.confirmRemove = null;
    this.structSeq++;
  }

  /** cg158: every file the person chose or dropped, shown the moment it is chosen. One engine call at a
   * time (the engine can take over a minute per file), but the page stays usable and the list refreshes
   * as each file finishes. */
  queue = $state<AddItem[]>([]);
  private pumping: Promise<void> | null = null;
  private itemSeq = 0;

  /** names still being added — kept for the buttons and tests that only need "is something in flight" */
  get addingNames(): string[] {
    return this.queue.filter((i) => i.state === "adding").map((i) => i.name);
  }

  /** Files chosen with the picker or dropped on the tab. Each is added on its own: one refusal does
   * not stop the rest, and every refusal is named on its own row. Resolves when the queue is empty. */
  addPaths(paths: string[]): Promise<void> {
    const { take, skipped } = splitTemplatePaths(paths, this.accepts);
    this.addError = null;
    this.addNote = null;
    const fresh: AddItem[] = [];
    for (const p of skipped) {
      fresh.push({ id: ++this.itemSeq, path: p, name: baseName(p), state: "failed", reason: refusedTypeText(p) });
    }
    for (const p of take) fresh.push({ id: ++this.itemSeq, path: p, name: baseName(p), state: "adding", reason: null });
    this.queue = [...this.queue, ...fresh];
    return this.pump();
  }

  retryAdd(id: number): Promise<void> {
    this.queue = this.queue.map((i) => (i.id === id && i.state === "failed" ? { ...i, state: "adding", reason: null } : i));
    return this.pump();
  }

  dismissAdd(id: number) {
    this.queue = this.queue.filter((i) => i.id !== id);
  }

  private setItem(id: number, patch: Partial<AddItem>) {
    this.queue = this.queue.map((i) => (i.id === id ? { ...i, ...patch } : i));
  }

  /** one add's deadline; a field so a test can shorten it */
  addWaitMs = ADD_WAIT_MS;

  private pump(): Promise<void> {
    if (this.pumping) return this.pumping;
    this.pumping = (async () => {
      try {
        for (;;) {
          const item = this.queue.find((i) => i.state === "adding");
          if (!item) break;
          try {
            const r = await withDeadline(templatesApi.add(item.path, { name: suggestName(item.path) || undefined }), this.addWaitMs, ADD_NO_ANSWER);
            this.setItem(item.id, { state: "added", name: r.added.name });
            ui.toast("ok", `Template “${r.added.name}” added`);
            await this.load();
            const id = item.id;
            setTimeout(() => this.dismissAdd(id), 8000);
          } catch (e) {
            this.setItem(item.id, { state: "failed", reason: addFailureText(errorMessage(e)) });
          }
        }
      } finally {
        this.pumping = null;
      }
    })();
    return this.pumping;
  }

  async choose() {
    try {
      const x = await shell.pickFiles();
      if (!x || x.cancelled) return;
      await this.addPaths(x.files ?? []);
    } catch (e) {
      this.addError = `The file chooser could not be opened — ${errorMessage(e)}`;
    }
  }

  async installSamples() {
    if (this.installingSamples) return;
    this.installingSamples = true;
    this.addError = null;
    try {
      const r = await templatesApi.samples();
      ui.toast("ok", `${plural(r.installed.length, "sample template")} installed`, "Fictional examples — remove them any time.");
      await this.load();
    } catch (e) {
      this.addError = errorMessage(e);
    } finally {
      this.installingSamples = false;
    }
  }

  async remove(name: string) {
    if (this.removing) return;
    this.removing = true;
    try {
      await templatesApi.remove(name);
      ui.toast("ok", `Template “${name}” removed`, "Files already built from it stay where they are.");
      if (this.selected === name) this.close();
      this.confirmRemove = null;
      await this.load();
      await this.loadOutputs();
    } catch (e) {
      this.addError = errorMessage(e);
    } finally {
      this.removing = false;
    }
  }

  async openOutput(file: string, reveal: boolean) {
    this.opening = file;
    try {
      await templatesApi.open(file, reveal);
    } catch (e) {
      const status = parseCallError(e).status;
      ui.toast("warn", status === 404 ? "That file is no longer where it was saved" : reveal ? "Could not show it in Finder" : "Could not open it", status === 404 ? "It may have been moved or deleted. Make it again from its sample." : errorMessage(e));
      void this.loadOutputs();
    } finally {
      this.opening = null;
    }
  }
}

export const templatesStore = new TemplatesStore();
importer.onTemplateDrop = (paths) => void templatesStore.addPaths(paths);
