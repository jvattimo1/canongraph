// The guided tour, as data. Seven steps, one per place in the app; some have two beats (ask → hover a citation). Every beat
// names the REAL control it spotlights (a `data-tour` anchor) and the real signal that completes it.
// Copy rule: at most two short sentences per beat.

import type { Screen } from "../stores/ui.svelte";
import type { Signal } from "./signals";
import { conflictsShown } from "../features";

export interface Beat {
  id: string;
  /** the screen the beat happens on (the tour takes the person there) */
  screen: Screen;
  screenParam?: string;
  /** `[data-tour="…"]` to spotlight; the first one present wins; none = a centred card (no anchors at all = always a centred card) */
  anchors: string[];
  title: string;
  body: string;
  /** what completes it */
  on: Signal[];
  /** an escape hatch shown when the real thing is not possible here (no checks waiting, no AI
   * client installed) — it never pretends the action happened */
  fallback?: { when: "no-anchor"; label: string; body: string };
  /** copy for when a later anchor in the list is the one on screen (the ideal control is not) */
  variants?: Record<string, { title: string; body: string }>;
}

export interface Step {
  n: number;
  title: string;
  beats: Beat[];
}

const ALL_STEPS: Step[] = [
  {
    n: 1,
    title: "Add a document",
    beats: [
      {
        id: "drop",
        screen: "library",
        anchors: ["import", "library-drop"],
        title: "Drop a file anywhere",
        body: "Drag a document onto this window, or use Import for files or a whole folder (⌘O). It is searchable at once; its people and facts follow as it is read.",
        on: ["doc-added"],
      },
    ],
  },
  {
    n: 2,
    title: "Ask it something",
    beats: [
      {
        id: "ask",
        screen: "ask",
        anchors: ["ask-input"],
        title: "Ask a question",
        body: "Type a question in your own words and press Return. Try “Who is the CFO of Harbor Analytics?”",
        on: ["asked"],
      },
      {
        id: "hover",
        screen: "ask",
        anchors: ["citation", "ask-cards"],
        title: "Every answer shows its source",
        body: "Point at a passage. The graph lights up the people and companies it names.",
        on: ["citation-hovered"],
      },
    ],
  },
  {
    n: 3,
    title: "See the graph",
    beats: [
      {
        id: "graph",
        screen: "graph",
        anchors: ["graph-hud"],
        title: "Your project, drawn",
        body: "Every person, company and fact it found, with the links between them. Click a node for what the project knows and the quote behind each fact; a dashed ring means tentative.",
        on: ["fact-opened"],
      },
    ],
  },
  {
    n: 4,
    title: "Undo anything",
    beats: [
      {
        id: "undo",
        screen: "activity",
        anchors: ["activity-undo"],
        title: "Everything it adds can be undone",
        body: "Each pass it made on its own is listed in Findings › History with an exact Undo. Try one — you can re-add the document any time.",
        on: ["undone"],
        fallback: { when: "no-anchor", label: "Next", body: "Nothing has been added on its own yet. Each pass shows up here, with an Undo, as documents are read." },
      },
    ],
  },
  {
    n: 5,
    title: "See where documents disagree",
    beats: [
      {
        id: "decide",
        screen: "conflicts",
        anchors: ["conflict-item"],
        title: "Two documents disagree",
        body: "Each disagreement is stated in plain words with both quotes. Open either one at its page to verify it, then mark which is right — or leave it; nothing is waiting on you.",
        on: ["conflict-checked", "history-recorded", "decided"],
        fallback: { when: "no-anchor", label: "Next", body: "Your documents agree — nothing to verify right now." },
      },
    ],
  },
  {
    n: 6,
    title: "Conflicts",
    beats: [
      {
        id: "conflicts",
        screen: "conflicts",
        anchors: [],
        title: "Where sources disagree",
        body: "When two documents give different values for the same thing, it shows both quotes here, one decision per fact. Nothing is overwritten without you.",
        on: [],
      },
    ],
  },
  {
    n: 7,
    title: "Connect your AI",
    beats: [
      {
        id: "connect",
        screen: "settings",
        screenParam: "connections",
        anchors: ["connect-ai"],
        title: "Give your AI this project",
        body: "One click adds CanonGraph to Claude, Cursor or Codex. They then answer from your documents, with the same quotes.",
        on: ["connected"],
      },
    ],
  },
];

/** PURE. Can a person always move on from this beat? Yes: every beat has a Next (or Finish) button —
 * a tour that waits for an action the person cannot take here (no file handy, no checks waiting)
 * used to leave step 1 with no way forward. */
export function isLastBeat(index: number): boolean {
  return index >= STEPS.flatMap((s) => s.beats).length - 1;
}

/** The steps a person is shown: all of them, minus the two about Conflicts while that feature is
 * switched off (lib/features.ts), numbered 1..n. Filled in place by refreshTutorial(). */
export const STEPS: Step[] = [];
export const BEATS: Beat[] = [];

/** PURE. Which step a beat belongs to. */
export function stepOf(beatIndex: number): Step {
  let i = 0;
  for (const s of STEPS) {
    if (beatIndex < i + s.beats.length) return s;
    i += s.beats.length;
  }
  return STEPS[STEPS.length - 1];
}

/** The getting-started checklist: ticks from real signals, inside or outside the tour. */
const ALL_CHECKLIST: { id: string; label: string; on: Signal[]; screen: Screen; param?: string }[] = [
  { id: "doc", label: "Add a document", on: ["doc-added"], screen: "library" },
  { id: "ask", label: "Ask a question", on: ["asked"], screen: "ask" },
  { id: "fact", label: "Open a fact and its quote", on: ["fact-opened"], screen: "graph" },
  { id: "decide", label: "Check a disagreement in Conflicts", on: ["conflict-checked", "decided", "history-recorded"], screen: "conflicts" },
  { id: "connect", label: "Connect your AI", on: ["connected"], screen: "settings", param: "connections" },
];
export const CHECKLIST: typeof ALL_CHECKLIST = [];

/** Fill STEPS, BEATS and CHECKLIST (in place, so every importer sees them) from the Conflicts switch.
 * Runs once at load; call it again after flipping the switch (tests). */
export function refreshTutorial(): void {
  const on = conflictsShown();
  const steps = ALL_STEPS.filter((s) => on || !s.beats.some((b) => b.screen === "conflicts")).map((s, i) => ({ ...s, n: i + 1 }));
  STEPS.splice(0, STEPS.length, ...steps);
  BEATS.splice(0, BEATS.length, ...steps.flatMap((s) => s.beats));
  CHECKLIST.splice(0, CHECKLIST.length, ...ALL_CHECKLIST.filter((c) => on || c.screen !== "conflicts"));
}
refreshTutorial();

/** First-visit tips: one each, dismissible, never again. */
export const TIPS: Record<string, { title: string; body: string; anchor: string }> = {
  schema: { title: "The shape of your project", body: "These are the kinds of thing it looks for. It adds new ones on its own when your documents call for them — every change can be undone.", anchor: "schema-head" },
  packs: { title: "Packs", body: "A pack teaches it a domain — projects and finance, software, research. Turn one on and new documents are read with it.", anchor: "packs" },
  tables: { title: "Tables stay tables", body: "Spreadsheets and CSVs keep their rows. Ask about a number and the answer cites the exact cell.", anchor: "table-viewer" },
  worlds: { title: "Make the graph yours", body: "Pick a world and a layout. A world skins the whole app; the layout is saved per project, and motion follows your system setting.", anchor: "graph-hud" },
  sources: { title: "Sources that keep themselves current", body: "Watch a folder and new or changed files are read on their own, into the project you choose.", anchor: "sources" },
};

/** s8: the tip ids not yet seen. While none is left, nothing needs to watch the page for a tip's surface. */
export function unseenTipIds(tipsSeen: Record<string, boolean>, tips: Record<string, unknown> = TIPS): string[] {
  return Object.keys(tips).filter((id) => !tipsSeen[id]);
}
