// cg338 — "This week": what happened on the project in the last days. The engine composes it from what it already
// holds (no model); the page lists it and copies it as plain text for a status e-mail. Tests: tests/cg338-week.test.ts.

import { call } from "./api";
import { conflictsShown } from "./features";

export interface WeekLine {
  text: string;
  doc_id?: string;
  locator?: string;
  /** a closing remark under a section, not one of its counted lines */
  note?: boolean;
}

export interface WeekSection {
  key: string;
  title: string;
  lines: WeekLine[];
  /** how many more there are than the lines shown */
  more: number;
}

export interface WeekView {
  from: string;
  to: string;
  /** the Mac's calendar dates of from and to (cg340); the header and Copy show these */
  from_day?: string;
  to_day?: string;
  days: number;
  sections: WeekSection[];
  /** parts that could not be read this time, in words */
  skipped: string[];
  empty: boolean;
  /** the whole view as plain text (what Copy copies) */
  text: string;
}

export const weekApi = {
  get: (days = 7) => call<WeekView>(`/api/v1/week?days=${days}`),
};

/** "Nothing new in the last 7 days." */
export const emptyLine = (days: number): string => `Nothing new in the last ${days === 1 ? "day" : `${days} days`}.`;

/** The lines a section draws: its counted lines, then "and N more" (the engine's note line stays last). */
export function drawn(s: WeekSection): { lines: WeekLine[]; notes: WeekLine[]; more: string | null } {
  return { lines: s.lines.filter((l) => !l.note), notes: s.lines.filter((l) => l.note), more: s.more > 0 ? `and ${s.more} more` : null };
}

/** The sentence under the lists when a part could not be read: "Could not be read this time: calls, figures." */
export const skippedLine = (v: WeekView): string => (v.skipped.length ? `Could not be read this time: ${v.skipped.join(", ")}.` : "");

/** What Copy copies: the engine's own text, else the same text made from the sections. */
/** PURE. The week as a person may see it: with Conflicts switched off (lib/features.ts) the engine's
 * "Disagreements to check" section is left out, and so is its copy of the plain text (Copy then
 * builds the text from the sections that are shown). */
export function visibleWeek(v: WeekView): WeekView {
  if (conflictsShown()) return v;
  const sections = v.sections.filter((s) => s.key !== "disagreements");
  if (sections.length === v.sections.length) return v;
  return { ...v, sections, text: "", empty: v.empty || !sections.some((s) => s.lines.length > 0) };
}

export function copyText(v: WeekView): string {
  if (v.text) return v.text;
  const day = (s: string) => s.slice(0, 10);
  const from = v.from_day ?? day(v.from), to = v.to_day ?? day(v.to);   // cg340: the Mac's dates
  const out = [`This week: ${from} to ${to}`];
  if (v.empty) out.push("", emptyLine(v.days));
  for (const s of v.sections) {
    const d = drawn(s);
    out.push("", s.title, ...d.lines.map((l) => `- ${l.text}`));
    if (d.more) out.push(`- ${d.more}`);
    out.push(...d.notes.map((n) => n.text));          // cg339: the note under the list, as the page shows it
  }
  const sk = skippedLine(v);
  if (sk) out.push("", sk);
  return out.join("\n");
}
