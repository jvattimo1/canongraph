// cg153 — the rail's places. A place is what the person is doing (Documents, Ask, Findings,
// Templates, Calls); it holds one or more of the existing screens, shown as tabs. Screen ids and
// routes are unchanged (deep links, ⌘ shortcuts, the palette and `ui.route.screen` readers keep
// working); this file only maps a screen to its place. PURE (tested in tests/cg153-places.test.ts).

import type { Screen } from "./stores/ui.svelte";

export type Place = "overview" | "documents" | "ask" | "findings" | "outputs" | "calls" | "projects";

export interface PlaceTab {
  screen: Screen;
  label: string;
}

export interface PlaceDef {
  id: Place;
  label: string;
  icon: string;
  tabs: PlaceTab[];
}

// cg171: Overview is first — the screen a project with documents opens on (see openingScreen in
// lib/briefing.ts). An empty project opens on Documents. The Briefing screen and its route still
// work (a link, the address) but it has no entry on the rail: its new-since lines are a strip on
// the Overview.
export const PLACES: PlaceDef[] = [
  { id: "overview", label: "Overview", icon: "sunrise", tabs: [{ screen: "overview", label: "Overview" }] },
  { id: "documents", label: "Documents", icon: "library", tabs: [{ screen: "library", label: "Documents" }] },
  { id: "ask", label: "Ask", icon: "ask", tabs: [{ screen: "ask", label: "Ask" }] },
  {
    id: "findings",
    label: "Findings",
    icon: "graph",
    // cg164b: Conflicts is off the rail (the owner could not make sense of that screen). Its
    // screen and route stay, reached from links (the Briefing's "→ Findings", search, ⌘7); like
    // Settings it then belongs to no place.
    tabs: [
      { screen: "findings", label: "Findings" },
      { screen: "graph", label: "Links" },
      { screen: "activity", label: "History" },
    ],
  },
  {
    id: "outputs",
    label: "Templates",          // 25 Dec 2026: one screen, samples and what was made from them
    icon: "layers",
    tabs: [
      { screen: "templates", label: "Templates" },
    ],
  },
  { id: "calls", label: "Calls", icon: "call", tabs: [{ screen: "calls", label: "Calls" }] },
  // cg359: the project map has its own place on the rail (it was only a small button beside the project name)
  { id: "projects", label: "Projects", icon: "map", tabs: [{ screen: "projects", label: "Projects" }] },
];

/** The place a screen lives in; null for Settings and Schema (reached from the rail's foot) and
 *  Conflicts (reached from links only, cg164b). */
export function placeOf(screen: Screen): PlaceDef | null {
  return PLACES.find((p) => p.tabs.some((t) => t.screen === screen)) ?? null;
}

/** The title a screen shows in the top bar. Never blank: every route has one. */
export const TITLES: Record<Screen, string> = {
  overview: "Overview",
  briefing: "Briefing",
  ask: "Ask",
  activity: "History",
  library: "Documents",
  templates: "Templates",
  panels: "Panels",
  projects: "Projects",
  findings: "Findings",
  graph: "Links",
  calls: "Calls",
  conflicts: "Conflicts",
  schema: "Schema",
  settings: "Settings",
};

/** "Findings › Links" for a tab of a multi-screen place, else the screen's own title. */
export function screenTitle(screen: Screen): string {
  const p = placeOf(screen);
  const own = TITLES[screen] || screen;
  return p && p.tabs.length > 1 && own !== p.label ? `${p.label} › ${own}` : own;
}

/** Which tab a place opens on: the last one used there, if it is still one of its tabs. */
export function placeTarget(place: PlaceDef, last: Partial<Record<Place, Screen>>): Screen {
  const remembered = last[place.id];
  return remembered && place.tabs.some((t) => t.screen === remembered) ? remembered : place.tabs[0].screen;
}

/** The memory after visiting `screen` (unchanged for screens outside every place). */
export function rememberTab(last: Partial<Record<Place, Screen>>, screen: Screen): Partial<Record<Place, Screen>> {
  const p = placeOf(screen);
  if (!p || last[p.id] === screen) return last;
  return { ...last, [p.id]: screen };
}
