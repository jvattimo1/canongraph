// App-wide UI state: the route, theme, motion, the ⌘K palette and toasts.

import { leaveScreen } from "../scope";
import { PLACES, placeTarget, rememberTab, type Place } from "../places";
import { redirect } from "../panelsAddress";
import { usageEvent } from "../usageEvent";
import { conflictsShown } from "../features";

export type Screen = "overview" | "findings" | "briefing" | "ask" | "activity" | "library" | "calls" | "templates" | "panels" | "projects" | "graph" | "conflicts" | "schema" | "settings";
export const SCREENS: Screen[] = ["overview", "findings", "briefing", "ask", "activity", "library", "calls", "templates", "panels", "projects", "graph", "conflicts", "schema", "settings"];

export interface Route {
  screen: Screen;
  param: string | null;
}

/** PURE. `#/library/northwind-cim` → {screen: "library", param: "northwind-cim"}. */
export function parseHash(hash: string): Route {
  const h = String(hash || "").replace(/^#\/?/, "");
  const [head, ...rest] = h.split("/");
  const known = (SCREENS as string[]).includes(head) && !(head === "conflicts" && !conflictsShown());
  const screen = known ? (head as Screen) : "ask";
  const param = rest.length ? decodeURIComponent(rest.join("/")) : null;
  return redirect({ screen, param: screen === head ? param : null });
}

export function routeHash(r: Route): string {
  return `#/${r.screen}${r.param ? "/" + encodeURIComponent(r.param) : ""}`;
}

export type Theme = "dark" | "light" | "system";

export interface Toast {
  id: number;
  tone: "ok" | "info" | "warn" | "danger";
  title: string;
  detail?: string;
}

function readPref<T extends string>(key: string, fallback: T): T {
  try {
    return (localStorage.getItem(key) as T) || fallback;
  } catch {
    return fallback;
  }
}

function readTabs(): Partial<Record<Place, Screen>> {
  try {
    const v = JSON.parse(localStorage.getItem("cg.placeTabs") || "{}");
    return v && typeof v === "object" ? v : {};
  } catch {
    return {};
  }
}

function writePref(key: string, v: string) {
  try {
    localStorage.setItem(key, v);
  } catch {
    /* preference only */
  }
}

class UiStore {
  route = $state<Route>({ screen: "ask", param: null });
  /** cg367: the New project form is open (Settings, Project, at the top). Set from anywhere that
   *  offers "New project" (the project menu, the map), so the person lands on the form itself. */
  newProject = $state(false);
  startNewProject() {
    this.newProject = true;
    this.go("settings", "memories");
  }
  theme = $state<Theme>(readPref<Theme>("cg.theme", "dark"));
  reducedMotion = $state<boolean>(readPref<string>("cg.reducedMotion", "false") === "true");
  paletteOpen = $state(false);
  toasts = $state<Toast[]>([]);
  /** the one success moment on screen (an import finished, a type earned trust) */
  moment = $state<{ id: number; title: string; detail?: string; icon: string } | null>(null);
  /** the keyboard shortcuts overlay (?) */
  shortcutsOpen = $state(false);
  private momentTimer: ReturnType<typeof setTimeout> | null = null;
  /** entity id shown in the dossier drawer (Graph + Ask share it) */
  dossierId = $state<string | null>(null);
  /** the Context pack dialog (a cited Markdown brief for a question or topic) */
  contextPackOpen = $state(false);
  contextPackSeed = $state<string>("");
  /** a table open in the table viewer: its sql_name, and optionally a row to reveal */
  tableOpen = $state<{ sql: string; row?: number | null } | null>(null);
  /** bumped by "/" — the Ask input focuses itself when it changes */
  focusAsk = $state(0);
  /** cg153: the last tab used in each rail place (Findings → Links, …), per install */
  placeTabs = $state<Partial<Record<Place, Screen>>>(readTabs());
  private toastSeq = 0;
  /** u1: the last screen counted in the usage log, so a change of screen counts once (never a refresh, never a change of parameter) */
  private screenCounted: Screen | null = null;
  private countScreen(screen: Screen) {
    if (screen === this.screenCounted) return;
    this.screenCounted = screen;
    usageEvent(`screen_${screen}`);
  }

  private noteTab(screen: Screen) {
    const next = rememberTab(this.placeTabs, screen);
    if (next === this.placeTabs) return;
    this.placeTabs = next;
    writePref("cg.placeTabs", JSON.stringify(next));
  }

  /** cg153: open a rail place on the tab last used there (its first tab the first time). */
  goPlace(id: Place) {
    const p = PLACES.find((x) => x.id === id);
    if (p) this.go(placeTarget(p, this.placeTabs));
  }

  /** `replace`: swap the address instead of adding a history step (the opening screen). */
  go(screen: Screen, param: string | null = null, replace = false) {
    // the Conflicts screen is unreachable while the feature is switched off: fall back to the default screen
    if (screen === "conflicts" && !conflictsShown()) {
      screen = "ask";
      param = null;
    }
    const r = redirect({ screen, param });
    screen = r.screen as Screen;
    if (screen !== this.route.screen) leaveScreen();
    this.route = r;
    this.noteTab(screen);
    this.countScreen(screen);
    if (typeof location !== "undefined") {
      const h = routeHash(r);
      if (location.hash !== h) (replace ? history.replaceState : history.pushState).call(history, null, "", h);
    }
  }

  syncFromHash() {
    if (typeof location === "undefined") return;
    const next = parseHash(location.hash);
    if (next.screen !== this.route.screen) leaveScreen();
    this.route = next;
    this.noteTab(next.screen);
    this.countScreen(next.screen);
  }

  setTheme(t: Theme) {
    this.theme = t;
    writePref("cg.theme", t);
    this.applyTheme();
  }

  setReducedMotion(v: boolean) {
    this.reducedMotion = v;
    writePref("cg.reducedMotion", String(v));
    this.applyTheme();
  }

  get effectiveTheme(): "dark" | "light" {
    if (this.theme !== "system") return this.theme;
    if (typeof matchMedia === "undefined") return "dark";
    return matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark";
  }

  get motionReduced(): boolean {
    if (this.reducedMotion) return true;
    return typeof matchMedia !== "undefined" && matchMedia("(prefers-reduced-motion: reduce)").matches;
  }

  applyTheme() {
    if (typeof document === "undefined") return;
    document.documentElement.dataset.theme = this.effectiveTheme;
    document.documentElement.dataset.reducedMotion = String(this.reducedMotion);
  }

  toast(tone: Toast["tone"], title: string, detail?: string, ms = 4200) {
    const id = ++this.toastSeq;
    this.toasts = [...this.toasts, { id, tone, title, detail }];
    setTimeout(() => this.dismiss(id), ms);
  }

  /** A small celebration. Never stacks: a newer moment replaces the current one. */
  celebrate(title: string, detail?: string, icon = "check") {
    const id = ++this.toastSeq;
    this.moment = { id, title, detail, icon };
    if (this.momentTimer) clearTimeout(this.momentTimer);
    this.momentTimer = setTimeout(() => (this.moment = null), 3200);
  }

  dismiss(id: number) {
    this.toasts = this.toasts.filter((t) => t.id !== id);
  }
}

export const ui = new UiStore();
