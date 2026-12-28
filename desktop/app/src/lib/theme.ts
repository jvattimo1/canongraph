// The WebGL canvas cannot read CSS, so it reads the tokens once per theme through here. Colors are
// never written in code: they come out of tokens.css via getComputedStyle, and alpha variants are
// derived arithmetically from those values.

import { typeVar } from "./palette";
import { WORLDS, rgb, type World } from "./worlds";

export interface GraphTheme {
  bg: string;
  grid: string;
  vignette: string;
  edge: string;
  edgeHover: string;
  label: string;
  labelDim: string;
  accent: string;
  ok: string;
  evidence: string;
  hullAlpha: number;
  hullStrokeAlpha: number;
  fade: number;
  type: (t: string) => string;
  fontSans: string;
  fontMono: string;
}

function cssVar(name: string, el: Element = document.documentElement): string {
  return getComputedStyle(el).getPropertyValue(name).trim();
}

export function readGraphTheme(): GraphTheme {
  const cache = new Map<string, string>();
  return {
    bg: cssVar("--graph-bg"),
    grid: cssVar("--graph-grid"),
    vignette: cssVar("--graph-vignette"),
    edge: cssVar("--graph-edge"),
    edgeHover: cssVar("--graph-edge-hover"),
    label: cssVar("--graph-label"),
    labelDim: cssVar("--graph-label-dim"),
    accent: cssVar("--accent"),
    evidence: cssVar("--evidence"),
    ok: cssVar("--ok"),
    hullAlpha: Number(cssVar("--graph-hull-alpha")) || 0.07,
    hullStrokeAlpha: Number(cssVar("--graph-hull-stroke-alpha")) || 0.18,
    fade: Number(cssVar("--graph-fade")) || 0.08,
    type(t: string) {
      const v = typeVar(t);
      let c = cache.get(v);
      if (!c) {
        c = cssVar(v);
        cache.set(v, c);
      }
      return c;
    },
    fontSans: cssVar("--font-sans"),
    fontMono: cssVar("--font-mono"),
  };
}

/** Parse "#rrggbb", "#rgb" or "rgb(a)(…)" into channels. Unknown input → mid grey, never a throw. */
export function parseColor(c: string): [number, number, number, number] {
  const s = String(c || "").trim();
  if (s.startsWith("#")) {
    let h = s.slice(1);
    if (h.length === 3) h = h.split("").map((x) => x + x).join("");
    const n = parseInt(h.slice(0, 6), 16);
    const a = h.length === 8 ? parseInt(h.slice(6, 8), 16) / 255 : 1;
    return [(n >> 16) & 255, (n >> 8) & 255, n & 255, a];
  }
  const m = /rgba?\(([^)]+)\)/.exec(s);
  if (m) {
    const p = m[1].split(",").map((x) => parseFloat(x));
    return [p[0] || 0, p[1] || 0, p[2] || 0, p.length > 3 ? p[3] : 1];
  }
  return [128, 128, 128, 1];
}

export function withAlpha(c: string, a: number): string {
  const [r, g, b] = parseColor(c);
  return "rgba(" + r + "," + g + "," + b + "," + Math.max(0, Math.min(1, a)).toFixed(3) + ")";
}

/** Linear mix of two colors (t = 0 → a, 1 → b). */
export function mix(a: string, b: string, t: number): string {
  const x = parseColor(a);
  const y = parseColor(b);
  const k = Math.max(0, Math.min(1, t));
  const ch = (i: number) => Math.round(x[i] + (y[i] - x[i]) * k);
  return "rgba(" + ch(0) + "," + ch(1) + "," + ch(2) + "," + (x[3] + (y[3] - x[3]) * k).toFixed(3) + ")";
}

// ---- worlds ------------------------------------------------------------------------------------


export interface WorldTheme extends GraphTheme {
  world: World;
  /** the world's label font family (canvas) */
  labelFamily: string;
}

/** PURE-ish. The app's graph theme with a world laid over it ("default" changes nothing). The skin
 * already put the world's colours into the tokens `base` was read from (types included — the graph
 * and the chrome share --type-N); this adds what only the canvas needs. */
export function applyWorld(base: GraphTheme, w: World = WORLDS.default): WorldTheme {
  if (w.id === "default") return { ...base, world: w, labelFamily: base.fontSans };
  return {
    ...base,
    world: w,
    bg: w.bg0,
    grid: "transparent",
    vignette: "transparent",
    edge: w.edge,
    edgeHover: w.edgeHover,
    label: w.label_,
    labelDim: w.labelDim,
    accent: rgb(w.sel),
    hullAlpha: base.hullAlpha * 0.8,
    fontSans: w.labelFont,
    fontMono: w.hudFont,
    labelFamily: w.labelFont,
  };
}
