// cg324 — the Panels screen is part of the Overview now: a saved panel is a block on the Overview's "Panels" tab, and a
// panel waiting for approval shows with the Overview's other proposals. The old address (#/panels, ⌘6, the command
// palette, a saved link, a skill's words) lands on that tab. PURE.
export const PANELS_TAB = "panels";

/** The route to use in place of the old Panels one; every other route is returned as it is. */
export function redirect<R extends { screen: string; param: string | null }>(r: R): R {
  return r.screen === "panels" ? ({ ...r, screen: "overview", param: PANELS_TAB } as R) : r;
}
