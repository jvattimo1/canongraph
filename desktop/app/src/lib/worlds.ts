// Worlds — the app's skins. Carried over from the original canvas viewer (canongraph/viewer.py
// THEMES) and grown (cg24) from a graph theme into a skin for the WHOLE app: selecting a world sets
// `<html data-world>`, and tokens.css maps the world's colours, faces, radius and motion onto every
// semantic token the chrome and the graph read. A world is more than a palette: it has an ambient
// atmosphere (the graph's, drawn BEHIND the WebGL graph, and a quieter one behind the app's
// panels — components/SkinBackdrop.svelte), a node treatment, type hues and its own HUD copy.
// "Default" is the CanonGraph look (light + dark) and draws no atmosphere. Themed worlds are
// dark-only.
//
// Colours live in tokens.css (--world-<id>-*), like every other colour in the app; this module holds
// the rest of a world (modes, fonts, copy) and resolves the colours once, lazily, from the tokens
// (the HUD and Settings previews paint every world, not just the current one).

export type WorldId = "default" | "forerunner" | "matrix" | "westeros" | "beach";
export type Ambient = "none" | "scan" | "rain" | "embers" | "shimmer";
export type Fall = "none" | "dataFall" | "snow" | "motes";
export type NodeStyle = "dot" | "line" | "glyph" | "metallic" | "bloom";
export type Grid = "lines" | "hexdot" | "columns" | "speckle" | "softdot";

type RGB = [number, number, number];

export interface World {
  id: WorldId;
  label: string;
  blurb: string;
  accent: RGB;
  accentSoft: RGB;
  /** focus / selection colour */
  sel: RGB;
  /** the cool secondary (snow, sea, the second hue) */
  aqua: RGB;
  bg0: string;
  bg1: string;
  bgMode: "radial" | "linear";
  grid: Grid;
  ambient: Ambient;
  fall: Fall;
  nodeStyle: NodeStyle;
  metalHi?: string;
  metalLo?: string;
  nodeDot: string;
  selDot: string;
  /** the world's ten type hues (previews; the live app reads them as --type-0…9); empty = Default */
  typeHues: string[];
  label_: string;
  labelDim: string;
  edge: string;
  edgeHover: string;
  labelFont: string;
  uiFont: string;
  hudFont: string;
  eyebrow: string;
  title: string;
  readout: string;
  search: string;
}

const MONO = 'ui-monospace, "SF Mono", SFMono-Regular, Menlo, Consolas, monospace';

type Meta = Omit<World, "accent" | "accentSoft" | "sel" | "aqua" | "bg0" | "bg1" | "metalHi" | "metalLo" | "typeHues" | "label_" | "labelDim" | "edge" | "edgeHover" | "nodeDot" | "selDot">;

const META: Record<WorldId, Meta> = {
  default: {
    id: "default", label: "CanonGraph", blurb: "The standard look — calm, precise, every hue at equal lightness.",
    bgMode: "radial", grid: "lines", ambient: "none", fall: "none", nodeStyle: "dot",
    labelFont: "", uiFont: "", hudFont: "", eyebrow: "Knowledge graph", title: "CanonGraph", readout: "Readout", search: "Find and focus an item…",
  },
  forerunner: {
    id: "forerunner", label: "Forerunner", blurb: "A HUD construct — hex lattice, a scan sweep and sparse data-streaks.",
    bgMode: "radial", grid: "hexdot", ambient: "scan", fall: "dataFall", nodeStyle: "line",
    labelFont: MONO, uiFont: '"Segoe UI", system-ui, -apple-system, "Helvetica Neue", sans-serif', hudFont: MONO,
    eyebrow: "Forerunner Memory Interface", title: "CanonGraph", readout: "Construct readout", search: "Search your project…",
  },
  matrix: {
    id: "matrix", label: "The Matrix", blurb: "Green code rain behind glyph nodes — the construct, loaded.",
    bgMode: "radial", grid: "columns", ambient: "rain", fall: "none", nodeStyle: "glyph",
    labelFont: MONO, uiFont: MONO, hudFont: MONO,
    eyebrow: "root@construct ~ %", title: "The Construct", readout: "System readout", search: "grep memory…",
  },
  westeros: {
    id: "westeros", label: "Westeros", blurb: "A maester's chronicle — forged metal, rising embers, falling snow.",
    bgMode: "radial", grid: "speckle", ambient: "embers", fall: "snow", nodeStyle: "metallic",
    labelFont: 'Georgia, "Times New Roman", serif', uiFont: 'Georgia, "Times New Roman", serif', hudFont: 'Georgia, "Times New Roman", serif',
    eyebrow: "Maester's Chronicle", title: "The Citadel Archive", readout: "The Ledger", search: "Search the chronicle…",
  },
  beach: {
    id: "beach", label: "Beach / Chill", blurb: "Dusk over water — a slow sun-band, drifting light-motes, soft bloom.",
    bgMode: "linear", grid: "softdot", ambient: "shimmer", fall: "motes", nodeStyle: "bloom",
    labelFont: '"Avenir Next", "Segoe UI", system-ui, sans-serif', uiFont: '"Avenir Next", "Segoe UI", system-ui, -apple-system, sans-serif', hudFont: '"Avenir Next", "Segoe UI", system-ui, sans-serif',
    eyebrow: "Sunset Drift", title: "Memory Lagoon", readout: "Beach log", search: "Search the lagoon…",
  },
};

function cssVar(name: string): string {
  if (typeof document === "undefined") return "";
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

function triple(v: string): RGB {
  const p = v.split(/[\s,]+/).map(Number).filter((n) => isFinite(n));
  return p.length >= 3 ? [p[0], p[1], p[2]] : [128, 128, 128];
}

const cache = new Map<WorldId, World>();

/** A world with its colours read from tokens.css (cached; the tokens do not change at runtime). */
export function world(id: WorldId): World {
  const hit = cache.get(id);
  if (hit && hit.bg0) return hit;
  const v = (k: string) => cssVar(`--world-${id}-${k}`);
  const w: World = {
    ...META[id],
    accent: triple(v("accent")),
    accentSoft: triple(v("accent-soft")),
    sel: triple(v("sel")),
    aqua: triple(v("aqua")),
    bg0: v("bg0"),
    bg1: v("bg1"),
    metalHi: v("metal-hi") || undefined,
    metalLo: v("metal-lo") || undefined,
    typeHues: id === "default" ? [] : Array.from({ length: 10 }, (_, i) => v(`h${i}`)).filter(Boolean),
    label_: v("label"),
    labelDim: v("label-dim"),
    edge: v("edge"),
    edgeHover: v("edge-hover"),
    nodeDot: v("node-dot"),
    selDot: v("sel-dot"),
  };
  cache.set(id, w);
  return w;
}

/** Every world, resolved (for the HUD) */
export const WORLDS: Record<WorldId, World> = new Proxy({} as Record<WorldId, World>, {
  get: (_t, k) => (typeof k === "string" && k in META ? world(k as WorldId) : undefined),
  has: (_t, k) => typeof k === "string" && k in META,
});

/** the colour the canvas uses when a hue cannot be read */
export function fallbackHue(): string {
  return cssVar("--world-fallback") || "gray";
}

export const WORLD_ORDER: WorldId[] = ["default", "forerunner", "matrix", "westeros", "beach"];

export function rgba(c: RGB, a: number): string {
  return `rgba(${c[0]},${c[1]},${c[2]},${a})`;
}

export function rgb(c: RGB): string {
  return `rgb(${c[0]},${c[1]},${c[2]})`;
}

/** PURE. "#rrggbb" + alpha → rgba() */
export function hexA(hex: string, a: number): string {
  if (!/^#[0-9a-f]{6}/i.test(hex)) return hex;
  const c = parseInt(hex.replace("#", "").slice(0, 6), 16);
  return `rgba(${(c >> 16) & 255},${(c >> 8) & 255},${c & 255},${a})`;
}

export function isWorld(x: unknown): x is WorldId {
  return typeof x === "string" && x in META;
}
