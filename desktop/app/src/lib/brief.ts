// cg317 — "Before this call": the page about the people you are about to speak to, made by the engine from stored
// material only (no model). These are the route's calls and the pure helpers the page and the recording card use.
import { call } from "./api";
import { conflictsShown } from "./features";

export interface BriefCall { id: string; title: string; date: string }
export interface BriefItem {
  text: string; owner?: string | null; due?: string | null; due_date?: string | null;
  status: "done" | "mentioned" | "not mentioned" | "new"; side: "theirs" | "ours" | "unassigned";
  call: BriefCall; ts: string; cite: string;
}
export interface BriefQuestion { text: string; source: "call" | "reading"; call: BriefCall; ts: string | null; cite: string }
export interface BriefFigure {
  what?: string | null; said?: string | null; period?: string | null; speaker?: string | null;
  documents_say?: string | null; document?: string | null; call: BriefCall; ts: string; cite: string;
}
export interface BriefPerson { name: string; calls: number; last_call: BriefCall | null }
export interface BriefPage {
  with: string[]; people: BriefPerson[]; last_call: BriefCall | null;
  open_items: BriefItem[]; waiting_on_us: BriefItem[]; questions: BriefQuestion[]; contradicted: BriefFigure[];
  lines: number; text: string;
}
export interface KnownPerson { name: string; calls: number; last: string }

const q = (s: string) => encodeURIComponent(s);

/** The engine's heading in the page's copy text (canongraph/calls/callbrief.py); its section comes last. */
const CONTRADICTED_HEAD = "Figures they stated that the documents contradict";

/** PURE. The page as a person may see it: with Conflicts switched off (lib/features.ts) the figures the documents
 * contradict are left out, of the page and of the text that "Copy as text" copies. */
function visibleBrief(p: BriefPage): BriefPage {
  if (conflictsShown() || !p?.contradicted?.length) return p;
  const lines = (p.text ?? "").split("\n");
  const at = lines.lastIndexOf(CONTRADICTED_HEAD);
  if (at >= 0) {
    lines.length = lines[at - 1] === "" ? at - 1 : at;
    if (p.last_call && !(p.open_items?.length || p.waiting_on_us?.length || p.questions?.length)) lines.push("Nothing is open from those calls.");
  }
  return { ...p, contradicted: [], text: lines.join("\n") };
}

export const briefApi = {
  get: (names: string[], project?: string | null) =>
    call<BriefPage>(`/api/v1/calls/brief?with=${q(names.join(", "))}${project ? `&project=${q(project)}` : ""}`).then(visibleBrief),
  people: (project?: string | null) =>
    call<{ people: KnownPerson[] }>("/api/v1/calls/brief/people" + (project ? "?project=" + q(project) : "")),
};

/** PURE. "Hazel Birchfield, Rowan Fernley" -> the clean list (one of each, at most ten, 120 characters each). */
export function splitNames(text: string | null | undefined): string[] {
  const out: string[] = [];
  for (const part of String(text ?? "").split(/[,;\n]/)) {
    const n = part.split(/\s+/).filter(Boolean).join(" ").slice(0, 120);
    if (n && !out.some((x) => x.toLowerCase() === n.toLowerCase())) out.push(n);
  }
  return out.slice(0, 10);
}

/** PURE. The names picked and the names typed, as one list (no name twice). */
export function chosenNames(picked: string[], typed: string): string[] {
  return splitNames([...picked, typed].join(", "));
}

export const BRIEF_SECTIONS = [
  { key: "open_items", label: "Open from earlier calls" },
  { key: "waiting_on_us", label: "They are waiting on us" },
  { key: "questions", label: "Open questions" },
  { key: "contradicted", label: "Figures they stated that the documents contradict" },
] as const;

/** PURE. The sections of a page that have lines, in reading order. */
export function briefSections(p: BriefPage | null | undefined): { key: (typeof BRIEF_SECTIONS)[number]["key"]; label: string; count: number }[] {
  if (!p) return [];
  return BRIEF_SECTIONS.map((s) => ({ ...s, count: (p[s.key] as unknown[]).length })).filter((s) => s.count > 0);
}

/** PURE. The line above the sections: when the last call was, or that there was none. */
export function lastCallLine(p: BriefPage): string {
  return p.last_call ? `Last call: ${p.last_call.date}, ${p.last_call.title}` : "No earlier call with them in this project.";
}

/** PURE. The people with no earlier call, said once each. */
export function noCallLines(p: BriefPage): string[] {
  return p.people.filter((x) => !x.calls).map((x) => `No earlier call with ${x.name} in this project.`);
}

/** PURE. A figure as one sentence (who said it, what the document says). */
export function figureLine(f: BriefFigure): string {
  const per = f.period ? ` (${f.period})` : "";
  return `${f.speaker || "They"} said ${f.what || "a figure"}: ${f.said ?? "—"}${per}; ${f.document || "a document"} says ${f.documents_say ?? "—"}`;
}

/** PURE. An item's small grey words: its due date and where it stands. */
export function itemNote(i: BriefItem): string {
  const bits: string[] = [];
  if (i.due) bits.push(`due ${i.due_date ?? i.due}`);
  if (i.status === "mentioned") bits.push("mentioned since, no sign it is finished");
  else if (i.status === "not mentioned") bits.push("not mentioned since");
  return bits.join(" · ");
}

/** PURE. "Brief for this call" is offered only when the call has names to look up. */
export function briefOffered(names: string[] | null | undefined): boolean {
  return !!names && names.length > 0;
}

/** PURE. Where the one line opens: the minute of a call line, else nothing to open (a figure's document is named). */
export function openMinute(ts: string | null | undefined): string | null {
  return ts && /^\d{1,2}:\d{2}(:\d{2})?$/.test(ts) ? ts : null;
}
