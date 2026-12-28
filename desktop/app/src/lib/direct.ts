// cg328 — an AI app's addition that CanonGraph checked and saved without asking: the mark on its block, what "Why"
// says, and the person's switch. PURE words; the engine decides what is saved and writes the checks in plain words.

/** What the engine serves on a block an AI app added directly (and nobody has edited since). */
export interface DirectMark {
  pid: string;
  by: string | null;
  score?: number | null;
  /** the checks that passed, in plain words */
  why: string[];
  undo: boolean;
}

export type DirectChoice = "ask" | "checked";
/** cg354 — when an AI app wants to switch the open project: ask once per session (default), every time, or never. */
export type SwitchChoice = "session" | "always" | "never";
export const SWITCH_TITLE = "When an AI app wants to switch project:";
export const SWITCH_CHOICES: { id: SwitchChoice; label: string }[] = [
  { id: "session", label: "Ask me once per session" },
  { id: "always", label: "Always ask" },
  { id: "never", label: "Never ask" },
];

export interface DirectSettings {
  /** the choice for every project */
  all: DirectChoice;
  /** this project's own choice, or null to follow the one for every project */
  project: DirectChoice | null;
  /** what applies now */
  mode: DirectChoice;
  daily: number;
  /** cg354 — what an AI app's wish to switch project asks of you */
  switch?: SwitchChoice;
}

/** PURE. The words at the head of the block: "Added by Claude Desktop". */
export function addedByLine(m: DirectMark): string {
  const by = (m.by ?? "").trim();
  return by ? `Added by ${by}` : "Added by an AI app";
}

/** PURE. "Why" lists the checks that passed; none is said as such (never an empty list). */
export function whyLines(m: DirectMark): string[] {
  const l = (m.why ?? []).map((w) => w.trim()).filter(Boolean);
  return l.length ? l : ["CanonGraph checked it before saving it."];
}

export const DIRECT_CHOICES: { id: DirectChoice | "follow"; label: string; hint: string }[] = [
  { id: "ask", label: "Always ask me", hint: "Every addition an AI app proposes waits for your approval." },
  { id: "checked", label: "When CanonGraph can check it", hint: "An AI app's addition is saved at once only when it adds (changes nothing already there), every figure is cited to a quote found in your documents, and nothing differs from what the page shows. It is marked as the app's and you can undo it in one click." },
  { id: "follow", label: "Same as my other projects", hint: "Follow the choice made for every project." },
];

export const DIRECT_TITLE = "Let AI apps add to my pages without asking when the app can check the addition";

/** PURE. The choice a project's select shows. */
export function projectChoice(s: DirectSettings): DirectChoice | "follow" {
  return s.project ?? "follow";
}

// cg337 — the Overview's quiet "recent changes" line: what AI apps added without asking, newest first.
export interface RecentChange { id: string; by: string | null; at: string | null; text: string; undone: boolean; undo: boolean }

/** PURE. "5 Dec" (local time), or "" when the engine gave no usable time. */
export function whenText(iso: string | null | undefined): string {
  const d = iso ? new Date(iso) : null;
  if (!d || isNaN(d.getTime())) return "";
  return `${d.getDate()} ${["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][d.getMonth()]}`;
}

/** PURE. The first row's words: "Added by an AI app without asking: <text> · <when>". Never empty text. */
export function recentLine(r: RecentChange): string {
  const text = (r.text ?? "").trim() || "a change to the page";
  const when = whenText(r.at);
  return `Added by an AI app without asking: ${text}${when ? ` · ${when}` : ""}`;
}

/** PURE. "and 2 more", or "" when there is nothing more. */
export function moreLine(n: number): string {
  return n > 0 ? `and ${n} more` : "";
}
