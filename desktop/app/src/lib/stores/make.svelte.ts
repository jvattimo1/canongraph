// Templates, steps 2 to 4 (25 Dec 2026): what the open project has for the chosen sample, the person's
// note and the parts they leave out, and handing the job to their AI app. The hand-over goes through
// the same two Rust commands as every other one (cg_launch_agent, cg_open_desktop_agent); this store
// adds no way to start anything. The request itself is written by the engine (canongraph/handoff.py).
import { SvelteSet } from "svelte/reactivity";
import { shell } from "../api";
import { errorMessage, errorReason, parseCallError } from "../errors";
import { agentBlockedReason, agentWorkingDirectory, desktopAgentState, desktopOpenNotice, isDesktopAgent, launchRefusal } from "../handoff";
import { handOverFailure, madeFrom, mergeLook, sourceMarksFor, templatesApi, type LookUp } from "../templates";
import type { AgentRow } from "../types";
import { library } from "./library.svelte";
import { memory } from "./memory.svelte";
import { templatesStore } from "./templates.svelte";

export interface Sent {
  to: string;
  template: string;
  project: string;
  at: number;
  /** what a desktop app's opening said (paste it if the chat is empty) */
  notice: string | null;
}

/** "ready", or the sentence saying what is missing. */
export function appState(a: AgentRow): { ready: boolean; why: string } {
  if (isDesktopAgent(a.id)) {
    const s = desktopAgentState(a, library.connectRows);
    return { ready: s.kind === "ready", why: s.text };
  }
  return { ready: !agentBlockedReason(a), why: "" };
}

const MAX_ROUNDS = 6;

export class MakeStore {
  sample = $state<string | null>(null);
  look = $state<LookUp | null>(null);
  status = $state<"idle" | "loading" | "loaded" | "error">("idle");
  lookError = $state<string | null>(null);
  /** the engine is older than this page: no look-up, the rest still explains itself */
  supported = $state(true);
  leftOut = new SvelteSet<string>();
  note = $state("");
  /** the person's own choice on source numbers; null = the usual one for this kind of file */
  private marksChoice = $state<boolean | null>(null);
  request = $state<string | null>(null);
  busy = $state<string | null>(null);
  error = $state<string | null>(null);
  sent = $state<Sent | null>(null);
  copied = $state(false);

  private seq = 0;
  /** counts every change to what the request says, so a reply written before one is never used */
  private wording = 0;

  /** Source numbers on the pages. */
  get marks(): boolean {
    return this.marksChoice ?? sourceMarksFor(this.look?.kind);
  }

  get allOut(): boolean {
    const l = this.look;
    return !!l && l.parts.length > 0 && !l.more && l.parts.every((p) => this.leftOut.has(p.id));
  }

  /** The new file, once there is one. */
  get made() {
    return this.sent && this.sent.project === memory.active ? madeFrom(templatesStore.outputs, this.sent) : null;
  }

  /** A sample was chosen: start clean and look it up. */
  async start(name: string | null) {
    this.sample = name;
    this.note = "";
    this.leftOut.clear();
    this.marksChoice = null;
    this.sent = null;
    await this.again();
  }

  /** The same sample, looked up again (another project, a retry). The note and the choices stay. */
  async again() {
    const my = ++this.seq;
    const { sample, sent } = this;
    const project = memory.active;
    this.look = null;
    this.request = null;
    this.error = null;
    this.lookError = null;
    if (sent && sent.project !== project) this.sent = null;
    this.status = sample && project ? "loading" : "idle";
    if (!sample || !project) return;
    try {
      let start = 0;
      for (let round = 0; round < MAX_ROUNDS; round++) {
        const r = await templatesApi.lookUp(sample, project, start);
        if (my !== this.seq) return;
        this.look = mergeLook(this.look, r);
        if (r.next == null || r.next <= start) break;
        start = r.next;
      }
      this.supported = true;
      this.status = "loaded";
    } catch (e) {
      if (my !== this.seq) return;
      if ([404, 405].includes(parseCallError(e).status ?? 0) && errorReason(e) !== "unknown_template") this.supported = false;
      this.status = "error";
      this.lookError = errorMessage(e);
    }
  }

  setIncluded(id: string, on: boolean) {
    if (on) this.leftOut.delete(id);
    else this.leftOut.add(id);
    this.reworded();
  }

  setNote(v: string) {
    this.note = v;
    this.reworded();
  }

  setMarks(on: boolean) {
    this.marksChoice = on;
    this.reworded();
  }

  private reworded() {
    this.wording++;
    this.request = null;
  }

  /** The request as the engine writes it now, or null with `error` set. */
  private async fetchRequest(): Promise<string | null> {
    const l = this.look;
    if (!l) return null;
    if (this.request) return this.request;
    const my = this.seq;
    const ids = (...s: string[]) => l.parts.filter((p) => s.includes(p.status)).map((p) => p.id);
    try {
      const said = this.wording;
      const r = await templatesApi.request({
        name: l.template, project: l.project, version: l.version, leave_out: [...this.leftOut], note: this.note.trim(),
        not_found: ids("none"), not_looked: ids("skipped", "later"), source_marks: this.marks,
      });
      if (my !== this.seq) return null;
      // the note or a choice changed while it was being written: ask for the one that says so
      if (said !== this.wording) return await this.fetchRequest();
      this.request = r.request;
      return r.request;
    } catch (e) {
      if (my !== this.seq) return null;
      const why = errorReason(e);
      if (why === "sample_changed" || why === "project_changed") {
        if (why === "sample_changed") this.leftOut.clear();
        await this.again();
        this.error = why === "sample_changed"
          ? "The sample has changed since you chose its parts, so nothing was sent. Look through the parts again."
          : "Another project is open now, so nothing was sent. Check the project and try again.";
      } else {
        this.error = `The request could not be written, so nothing was sent. ${errorMessage(e)}`;
      }
      return null;
    }
  }

  async showRequest() {
    if (this.busy) return;
    this.busy = "show";
    this.error = null;
    await this.fetchRequest();
    this.busy = null;
  }

  /** Copy the request. The clipboard is asked for at once, with the text to follow: after a wait the
   * web view no longer counts the click as the person's. */
  async copy() {
    if (this.busy) return;
    this.busy = "copy";
    this.error = null;
    this.copied = false;
    const text = this.fetchRequest();
    try {
      if (!this.request && typeof ClipboardItem !== "undefined" && navigator.clipboard?.write) {
        const blob = text.then((t) => {
          if (!t) throw new Error("no request");
          return new Blob([t], { type: "text/plain" });
        });
        blob.catch(() => {});
        await navigator.clipboard.write([new ClipboardItem({ "text/plain": blob })]);
      } else {
        const t = await text;
        if (!t) return;
        await navigator.clipboard.writeText(t);
      }
      this.copied = true;
      setTimeout(() => (this.copied = false), 4000);
    } catch {
      if (await text) this.error = "The clipboard was not available. Select the request below and copy it.";
    } finally {
      this.busy = null;
    }
  }

  /** Hand the job over, then say so. Nothing is claimed before the launcher has answered. */
  async send(app: AgentRow) {
    if (this.busy || !this.look || this.allOut || !appState(app).ready) return;
    const name = app.name || "your AI app";
    this.busy = app.id;
    this.error = null;
    this.sent = null;
    const { template, project } = this.look;
    // the person may have moved on to another sample or project before the app has opened
    const here = () => this.sample === template && memory.active === project;
    try {
      const prompt = await this.fetchRequest();
      if (!prompt) return;
      const at = Date.now();
      let notice: string | null = null;
      if (isDesktopAgent(app.id)) notice = desktopOpenNotice(name, await shell.openDesktopAgent({ agent: app.id, prompt })).replace("the prompt below", "“See the request” below");
      else await shell.launchAgent({ agent: app.id, program: app.cli_path!, workingDirectory: agentWorkingDirectory(app)!, prompt });
      if (here()) this.sent = { to: name, template, project, at, notice };
    } catch (e) {
      if (here()) this.error = handOverFailure(launchRefusal(e), name);
    } finally {
      this.busy = null;
    }
  }
}

export const makeStore = new MakeStore();
