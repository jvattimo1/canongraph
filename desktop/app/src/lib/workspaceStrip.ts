// cg324 — "What you can do here": one quiet strip on the Overview, four short lines, each a working control. The same four
// lines are the empty state of a page of your own. PURE (the storage is passed in). Plain words: no "block", no jargon.

export type StripAction = "page" | "change" | "text" | "table" | "diagram" | "ai";

export interface StripLine {
  id: "page" | "change" | "add" | "ai";
  /** what a person can do */
  text: string;
  /** the controls on the line: a label each */
  controls: { action: StripAction; label: string }[];
}

export const STRIP_TITLE = "What you can do here";
export const STRIP_LINES: StripLine[] = [
  { id: "page", text: "Add a page of your own.", controls: [{ action: "page", label: "Add a page" }] },
  { id: "change", text: "Ask for a change in a sentence.", controls: [{ action: "change", label: "Ask for a change" }] },
  { id: "add", text: "Add a written section, a table from your documents, or a diagram.", controls: [
    { action: "text", label: "Written section" },
    { action: "table", label: "Table" },
    { action: "diagram", label: "Diagram" },
  ] },
  { id: "ai", text: "Ask your AI app to build one.", controls: [{ action: "ai", label: "Copy a request" }] },
];

/** the sentence the last control copies, to paste into the AI app (it knows how to propose a page) */
export const AI_REQUEST = "In my CanonGraph project, add a page to the Overview with a short written section on the main points, a table from the documents, and a diagram of how it works. Show it to me to approve.";

export const STRIP_HIDE_LABEL = "Hide";

/** cg331: the compact strip is ONE row: the title, then every control as a button with a plain label, then Hide */
export const STRIP_COMPACT_LABELS: Record<StripAction, string> = { page: "Add a page", change: "Ask for a change", text: "Written section", table: "Table", diagram: "Diagram", ai: "Ask your AI app" };
export const STRIP_SHOW_LABEL = "What you can do here";
export const STRIP_KEY = "cg.overview.hint";

/** the words that must never appear in the strip (jargon) */
export const STRIP_BANNED = ["block", "op", "recipe", "proposal", "layout", "engine"];

export interface Store {
  getItem(k: string): string | null;
  setItem(k: string, v: string): void;
}

/** PURE. Has the person put the strip away? (storage that cannot be read: it is shown) */
export function stripHidden(s: Store | null | undefined): boolean {
  try {
    return s?.getItem(STRIP_KEY) === "hidden";
  } catch {
    return false;
  }
}
export function setStripHidden(s: Store | null | undefined, hidden: boolean): void {
  try {
    s?.setItem(STRIP_KEY, hidden ? "hidden" : "shown");
  } catch {
    /* a private window: the choice lasts until the page closes */
  }
}

/** PURE. Which lines are drawn: "Ask for a change" needs the box (it is off in the sample project and with no model) */
export function visibleLines(changeOn: boolean): (StripLine & { disabled: Partial<Record<StripAction, string>> })[] {
  return STRIP_LINES.map((l) => ({
    ...l,
    disabled: l.id === "change" && !changeOn ? { change: "Turn on Reading for this project to change the page by asking." } : {},
  }));
}
