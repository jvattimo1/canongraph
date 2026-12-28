// cg359 - measure text with the font a label is actually drawn in (a theme can make it monospace or serif), so the Network view's
// placement never guesses a proportional width. A canvas 2d context measures; results are cached per font and text, and the cache is
// dropped when the font changes. `makeMeasure` takes the canvas context and the font family as functions so tests can inject fakes.

import type { Measure } from "./network";

export interface TextMeter { font: string; measureText(s: string): { width: number } }

/** `family()` is the computed font-family of the label; `weights` are the CSS weights of the bold and the plain text. */
export function makeMeasure(ctx: () => TextMeter | null, family: () => string, weights: { bold: number; plain: number } = { bold: 600, plain: 500 }): Measure {
  const cache = new Map<string, number>();
  let seen = "";
  return (s, size, bold = false) => {
    const fam = family();
    if (fam !== seen) { cache.clear(); seen = fam; }                // the theme or the font changed: measure again
    const c = ctx();
    if (!c || !fam) return s.length * size * (bold ? 0.6 : 0.55);   // no canvas (a test, a locked-down view): the proportional estimate
    const font = `${bold ? weights.bold : weights.plain} ${Math.round(size * 100) / 100}px ${fam}`;
    const key = font + "|" + s;
    let w = cache.get(key);
    if (w === undefined) {
      c.font = font;
      w = c.measureText(s).width;
      if (cache.size > 4000) cache.clear();
      cache.set(key, w);
    }
    return w;
  };
}

let shared: CanvasRenderingContext2D | null | undefined;
/** The page's own canvas context (made once). */
export function pageContext(): TextMeter | null {
  if (shared === undefined) {
    try { shared = typeof document !== "undefined" ? document.createElement("canvas").getContext("2d") : null; } catch { shared = null; }
  }
  return shared ?? null;
}

/** The computed font-family of an element ("" when there is none yet). */
export const familyOf = (el: Element | null | undefined): string => (el && typeof getComputedStyle === "function" ? getComputedStyle(el).fontFamily : "");
