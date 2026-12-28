// Graph settings, per memory: the layout mode, node size, labels, motion, freeze. Plus the WORLD,
// which is not per memory (cg24): a world skins the whole app, so it is one app-wide preference
// (skin.ts WORLD_KEY), applied to <html data-world> before first paint by public/boot-skin.js and
// kept in `prefs.world` here so the graph, the HUD and Settings all read one place.
// Stored in localStorage (a preference, never engine state).

import { memory } from "./memory.svelte";
import { ui } from "./ui.svelte";
import { WORLDS, isWorld, type WorldId } from "../worlds";
import { WORLD_KEY } from "../skin";

export type LayoutMode = "force" | "clusters" | "radial" | "timeline";
export type SizeMode = "degree" | "uniform";
export type LabelMode = "auto" | "all" | "off";

export interface GraphPrefs {
  world: WorldId;
  layout: LayoutMode;
  size: SizeMode;
  labels: LabelMode;
  motion: boolean;
  freeze: boolean;
}

const DEFAULTS: GraphPrefs = { world: "default", layout: "force", size: "degree", labels: "auto", motion: true, freeze: false };
const KEY = (m: string) => `cg.graph.prefs.${m}`;
const LAYOUTS: LayoutMode[] = ["force", "clusters", "radial", "timeline"];

/** PURE. Stored JSON → complete, valid prefs (anything unknown falls back to the default). */
export function parsePrefs(raw: string | null): GraphPrefs {
  let o: Record<string, unknown> = {};
  try {
    o = raw ? (JSON.parse(raw) as Record<string, unknown>) : {};
  } catch {
    o = {};
  }
  return {
    world: isWorld(o.world) ? o.world : DEFAULTS.world,
    layout: LAYOUTS.includes(o.layout as LayoutMode) ? (o.layout as LayoutMode) : DEFAULTS.layout,
    size: o.size === "uniform" ? "uniform" : "degree",
    labels: o.labels === "all" || o.labels === "off" ? o.labels : "auto",
    motion: typeof o.motion === "boolean" ? o.motion : DEFAULTS.motion,
    freeze: o.freeze === true,
  };
}

/** PURE. The app-wide world: the saved one, else (first run after cg24) the world this memory used
 * to have — per-memory worlds are migrated once, never lost — else Default. */
export function resolveWorld(saved: string | null, memoryPrefs: GraphPrefs | null): WorldId {
  if (isWorld(saved)) return saved;
  return memoryPrefs?.world ?? "default";
}

function load(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

function save(key: string, v: string) {
  try {
    localStorage.setItem(key, v);
  } catch {
    /* preference only */
  }
}

class GraphPrefsStore {
  prefs = $state<GraphPrefs>({ ...DEFAULTS, world: resolveWorld(load(WORLD_KEY), null) });
  hudOpen = $state(false);
  private loadedFor: string | null = null;

  /** read this memory's prefs (once per memory); the world stays the app's */
  sync() {
    if (!memory.active) return; // not booted yet: keep the defaults, read the real project's prefs later
    const m = memory.active;
    if (this.loadedFor === m) return;
    this.loadedFor = m;
    const per = parsePrefs(load(KEY(m)));
    const saved = load(WORLD_KEY);
    const world = resolveWorld(saved, per);
    if (!isWorld(saved) && world !== "default") save(WORLD_KEY, world);
    this.prefs = { ...per, world };
    this.applySkin();
  }

  set<K extends keyof GraphPrefs>(k: K, v: GraphPrefs[K]) {
    this.prefs = { ...this.prefs, [k]: v };
    if (k === "world") {
      save(WORLD_KEY, String(v));
      this.applySkin();
      return;
    }
    const { world: _w, ...per } = this.prefs;
    save(KEY(memory.active ?? "default"), JSON.stringify(per));
  }

  get world() {
    return WORLDS[this.prefs.world];
  }

  /** motion is on only when the user wants it AND the system allows it */
  get motion(): boolean {
    return this.prefs.motion && !ui.motionReduced;
  }

  /** The world skins the whole app: tokens.css keys every skin off <html data-world>. */
  applySkin() {
    if (typeof document === "undefined") return;
    document.documentElement.dataset.world = this.prefs.world;
  }
}

export const graphPrefs = new GraphPrefsStore();
