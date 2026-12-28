// The app skin at boot: which world and which light/dark variant the document starts in. PURE.
//
// public/boot-skin.js runs the SAME logic as a classic script in <head>, before the stylesheet
// paints anything, so the chosen skin is there on the first frame (no flash of the default skin).
// It cannot import this module (it runs before any bundle), so tests/skin-boot.test.ts runs that
// file against this one over every input and fails if they ever disagree.

import { WORLD_ORDER, type WorldId } from "./worlds";

/** the world is ONE app-wide preference (a skin is the whole app, not one memory's graph) */
export const WORLD_KEY = "cg.world";
export const THEME_KEY = "cg.theme";
export const REDUCED_KEY = "cg.reducedMotion";

export interface BootSkin {
  world: WorldId;
  theme: "dark" | "light";
  reducedMotion: boolean;
}

export function bootSkin(get: (key: string) => string | null, prefersLight: boolean): BootSkin {
  const w = get(WORLD_KEY);
  const t = get(THEME_KEY);
  return {
    world: (WORLD_ORDER as string[]).includes(w ?? "") ? (w as WorldId) : "default",
    theme: t === "light" ? "light" : t === "system" ? (prefersLight ? "light" : "dark") : "dark",
    reducedMotion: get(REDUCED_KEY) === "true",
  };
}

/** stamp the skin on <html>: tokens.css keys every skin off these attributes */
export function stampSkin(root: { dataset: Record<string, string | undefined> }, s: BootSkin): void {
  root.dataset.world = s.world;
  root.dataset.theme = s.theme;
  root.dataset.reducedMotion = String(s.reducedMotion);
}
