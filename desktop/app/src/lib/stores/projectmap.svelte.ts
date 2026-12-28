// cg344 - the project map store. Layout changes (a card moved, a group drawn) show at once and are
// written after a short pause; a failed write says so and the next read brings back what the engine holds.
// Links are NOT written here: they go through projectCard.link (the one place links live).

import { projectCard, projectMapApi } from "../api";
import { errorMessage } from "../errors";
import { memory } from "./memory.svelte";
import { NO_FILTER, oneLine, KIND_MAX, NOTE_MAX, type Filters, type MapData, type MapGroup, type Pt } from "../projectmap";

class ProjectMapStore {
  data = $state<MapData | null>(null);
  status = $state<"idle" | "loading" | "loaded" | "error">("idle");
  error = $state<string | null>(null);
  busy = $state(false);
  filters = $state<Filters>({ ...NO_FILTER });
  view = $state<"map" | "list">(readView());
  /** cg355: Network (circles) or Cards. Network is the default; the choice is remembered beside Map / List. */
  layoutMode = $state<"network" | "cards">(readLayoutMode());
  legendOpen = $state<boolean>(readLegend());
  /** names whose saved position was written by "Arrange around" (not by the person's hand) */
  arranged = $state<string[]>(readArranged());
  /** the last "Arrange around", for Undo */
  lastArrange = $state<{ centre: string; prev: Record<string, Pt>; arrangedBefore: string[]; moved: string[]; hand: string[] } | null>(null);
  selected = $state<string | null>(null);
  private timer: ReturnType<typeof setTimeout> | null = null;
  private pending: { positions?: Record<string, Pt>; groups?: MapGroup[] } = {};

  async load(): Promise<void> {
    if (this.status !== "loaded") this.status = "loading";
    try {
      const d = await projectMapApi.get();
      if (d && Array.isArray(d.projects)) {
        this.data = d;
        this.status = "loaded";
        const have = new Set(d.projects.map((p) => p.name));
        if (this.arranged.some((n) => !have.has(n))) { this.arranged = this.arranged.filter((n) => have.has(n)); this.saveArranged(); }
        this.error = null;
        if (this.selected && !d.projects.some((p) => p.name === this.selected)) this.selected = null;
      }
    } catch (e) {
      if (!this.data) this.status = "error";
      this.error = errorMessage(e);
    }
  }

  setView(v: "map" | "list") {
    this.view = v;
    try { localStorage.setItem("cg.projects.view", v); } catch { /* preference only */ }
  }

  setLayoutMode(v: "network" | "cards") {
    this.layoutMode = v;
    try { localStorage.setItem(LAYOUT_KEY, v); } catch { /* preference only */ }
  }

  /** The key opens by itself the first time and is then closed by default: once it has been seen open it is remembered as seen. */
  markLegendSeen() {
    try { if (localStorage.getItem(LEGEND_SEEN_KEY) !== "1") localStorage.setItem(LEGEND_SEEN_KEY, "1"); } catch { /* preference only */ }
  }

  setLegend(open: boolean) {
    this.legendOpen = open;
    try { localStorage.setItem(LEGEND_KEY, open ? "open" : "closed"); } catch { /* preference only */ }
  }

  private saveArranged() {
    try { localStorage.setItem(ARRANGED_KEY, JSON.stringify(this.arranged.slice(0, 2000))); } catch { /* preference only */ }
  }

  /** "Arrange around" wrote these positions: they are not the person's own placing, so a later one may move them again.
   *  `hand` are the projects that were the person's own placing before (only moved when they said "rearrange everything"). */
  applyArrange(centre: string, positions: Record<string, Pt>, prev: Record<string, Pt>, hand: string[] = []) {
    const moved = Object.keys(positions);
    this.lastArrange = { centre, prev, arrangedBefore: [...this.arranged], moved, hand };
    this.arranged = [...new Set([...this.arranged, ...moved])];
    this.saveArranged();
    this.layout({ positions }, { auto: true });
  }

  /** Put every project the last "Arrange around" moved back where it was. */
  undoArrange(): boolean {
    const a = this.lastArrange;
    if (!a) return false;
    this.lastArrange = null;
    this.layout({ positions: a.prev }, { auto: true });
    const hand = new Set(a.hand);
    this.arranged = [...new Set([...a.arrangedBefore, ...a.moved.filter((n) => !hand.has(n))])];
    this.saveArranged();
    return true;
  }

  /** Layout: positions of cards and the list of groups. Shown now, written soon. */
  layout(patch: { positions?: Record<string, Pt>; groups?: MapGroup[] }, opts: { auto?: boolean } = {}) {
    if (!this.data) return;
    if (patch.positions && !opts.auto) {                // a card or circle the person moved is theirs now
      const names = Object.keys(patch.positions).filter((n) => this.arranged.includes(n));
      if (names.length) { this.arranged = this.arranged.filter((n) => !names.includes(n)); this.saveArranged(); }
    }
    if (patch.positions) {
      // a project that now has a saved position is no longer one the engine placed by itself
      const placed = (this.data.placed ?? []).filter((n) => !(n in patch.positions!));
      this.data = { ...this.data, positions: { ...this.data.positions, ...patch.positions }, placed };
    }
    if (patch.groups) this.data = { ...this.data, groups: patch.groups };
    if (patch.positions) this.pending.positions = { ...(this.pending.positions ?? {}), ...patch.positions };
    if (patch.groups) this.pending.groups = patch.groups;
    if (this.timer) clearTimeout(this.timer);
    this.timer = setTimeout(() => void this.flush(), 350);
  }

  async flush(): Promise<void> {
    if (this.timer) { clearTimeout(this.timer); this.timer = null; }
    const body = this.pending;
    this.pending = {};
    if (!body.positions && !body.groups) return;
    try {
      await projectMapApi.set(body);
      this.error = null;
    } catch (e) {
      this.error = errorMessage(e);
      void this.load();
    }
  }

  private async write(body: Record<string, unknown>): Promise<boolean> {
    this.busy = true;
    try {
      await this.flush();
      const d = await projectMapApi.set(body);
      if (d && Array.isArray(d.projects)) this.data = d;
      this.error = null;
      return true;
    } catch (e) {
      this.error = errorMessage(e);
      return false;
    } finally {
      this.busy = false;
    }
  }

  async setFacts(name: string, facts: { kind?: string | null; status?: "active" | "closed"; note?: string }): Promise<boolean> {
    const f: Record<string, unknown> = {};
    if ("kind" in facts) f.kind = facts.kind ? oneLine(facts.kind, KIND_MAX) : null;
    if (facts.status) f.status = facts.status;
    if ("note" in facts) f.note = oneLine(facts.note ?? "", NOTE_MAX);
    const ok = await this.write({ projects: { [name]: f } });
    if (ok && facts.status) {
      // the project dropdown leaves a closed project out (unless it is the one open now)
      memory.memories = memory.memories.map((m) => (m.name === name ? { ...m, status: facts.status === "closed" ? "closed" : undefined } : m));
    }
    return ok;
  }

  addKind = (name: string) => this.write({ kinds: { add: oneLine(name, KIND_MAX) } });
  renameKind = (from: string, to: string) => this.write({ kinds: { rename: { from, to: oneLine(to, KIND_MAX) } } });
  removeKind = (name: string) => this.write({ kinds: { remove: name } });

  /** The one place a line is drawn or taken away, on its existing route: both ways (default), or `direction` "reads":
   *  `a` reads `b` (cg348). */
  async link(a: string, b: string, on: boolean, direction: "both" | "reads" = "both"): Promise<boolean> {
    this.busy = true;
    try {
      if (direction === "reads") await projectCard.link(b, on, a, "reads");
      else await projectCard.link(b, on, a);
      await this.load();
      return true;
    } catch (e) {
      this.error = errorMessage(e);
      return false;
    } finally {
      this.busy = false;
    }
  }
}

const LAYOUT_KEY = "cg.projects.layout";
const LEGEND_KEY = "cg.projects.legend";
const LEGEND_SEEN_KEY = "cg.projects.legend.seen";
const ARRANGED_KEY = "cg.projects.arranged";

function readLayoutMode(): "network" | "cards" {
  try { return localStorage.getItem(LAYOUT_KEY) === "cards" ? "cards" : "network"; } catch { return "network"; }
}
function readLegend(): boolean {
  try {
    const v = localStorage.getItem(LEGEND_KEY);                       // what the person chose, if they ever did
    if (v === "open" || v === "closed") return v === "open";
    return localStorage.getItem(LEGEND_SEEN_KEY) !== "1";             // first visit: open; after it has been seen: closed
  } catch { return true; }
}
function readArranged(): string[] {
  try {
    const v = JSON.parse(localStorage.getItem(ARRANGED_KEY) ?? "[]");
    return Array.isArray(v) ? v.filter((x): x is string => typeof x === "string").slice(0, 2000) : [];
  } catch { return []; }
}

function readView(): "map" | "list" {
  try { return localStorage.getItem("cg.projects.view") === "list" ? "list" : "map"; } catch { return "map"; }
}

export const projectMap = new ProjectMapStore();
