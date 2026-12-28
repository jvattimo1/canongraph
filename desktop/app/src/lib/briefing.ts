// cg160 — Briefing: the screen a project opens on. It answers one question: what do I not yet know
// about this project? Design: ~/CanonGraph/Briefing — design (2026-11-30).md.
//
// PROPOSED ENGINE CONTRACT (the engine branch builds it; the page runs on mocks until then):
//   GET  /api/v1/briefing                     → Briefing (a saved view, never computed on a request)
//   POST /api/v1/briefing/caught-up {as_of}   → { marker, undo_token }
//   POST /api/v1/briefing/caught-up/undo {undo_token} → { marker }
//   POST /api/v1/briefing/later {line_id}     → { line_id, back_at }   (hidden three days)
//   POST /api/v1/briefing/client-questions {line_id} → { line_id, count }   (part 2; recorded only)
//   Settle reuses POST /api/v1/conflicts/check {entity_id, aspect, answer, keep_value?, note?}
//   and its undo, POST /api/v1/conflicts/undo_batch {batch_id}.
// Rules the engine keeps: one line, one place (an id appears in one section only); "disagrees" at
// most five, all found after the marker; "still_open" the top three by materiality that are not new,
// not settled, not on Later and not in `earlier`; `earlier` is the last caught-up batch, served
// until something new arrives. Everything below `Briefing` is PURE (tests/cg160-briefing.test.ts).

import type { Screen } from "./stores/ui.svelte";
import { conflictsShown } from "./features";

export type BriefingState = "ready" | "preparing" | "empty";

export interface BriefingHeader {
  project: string;
  /** ISO time of the "I'm caught up" marker; null = never pressed (everything is new) */
  since: string | null;
  /** ISO time the saved view was built */
  as_of: string;
  /** `partial`: files the reader closed after reading only part of them (still searchable) */
  coverage: { read: number; total: number; partial?: number };
  state: BriefingState;
  /** without permission to send passages to Claude the briefing is rules-only and says so */
  rules_only?: boolean;
  /** cg244: who reads for this project (the provider's label: "Claude Code", "Codex", ...) */
  reader?: string;
  /** cg164: how far Claude has checked the rules' candidates (absent when rules-only) */
  judge?: JudgeProgress;
}

export interface JudgeProgress {
  /** candidates with an answer at their current evidence */
  checked: number;
  /** all candidates the rules found */
  of: number;
  /** the judge is working now */
  running: boolean;
  /** this rebuild's calls: done of planned (only while running) */
  run?: { done: number; of: number };
}

export interface ArrivedLine {
  id: string;
  count: number;
  /** ISO time of the import (files within ten minutes are one import) */
  at: string;
  /** where they came from: a folder, an email, a drop */
  from: string;
  /** cg164 (page only): the first import's time when several imports are shown as one line */
  first?: string;
}

export interface Side {
  value: string;
  document: string;
  doc_id: string;
  /** ISO date of the document */
  date: string | null;
  /** page, sheet cell or slide: "p.14", "Sheet 2!C14" */
  where: string | null;
  /** the exact words relied on (checked word for word by the judge) */
  quote: string;
  char_start?: number | null;
  char_end?: number | null;
}

export interface DisagreeLine {
  id: string;
  /** one plain sentence, framed as the question to answer */
  question: string;
  sides: Side[];
  /** found after the marker */
  new: boolean;
  /** ISO time it was first found */
  since: string;
  /** "back" = new contradicting evidence after a settle; "later" = back from Later */
  returned?: "back" | "later" | null;
  /** for Settle (the conflicts check route) */
  entity_id: string;
  aspect: string;
}

export interface Briefing {
  header: BriefingHeader;
  arrived: ArrivedLine[];
  disagrees: DisagreeLine[];
  still_open: DisagreeLine[];
  /** open items beyond the three shown ("and 4 more → Findings") */
  more_open: number;
  /** uncertain findings, behind "N possible" */
  possible: number;
  /** the last caught-up batch, folded */
  earlier: { at: string; arrived: ArrivedLine[]; disagrees: DisagreeLine[] } | null;
  /** an import is running: the page covers what is read so far */
  working: { read: number; total: number } | null;
  /** cg151: the engine answered with its last saved view while it refreshes */
  updating?: boolean;
  /** cg166: that saved view waits for a new conflicts base (after an update re-groups them) */
  index_pending?: boolean;
}

export type SectionKey = "arrived" | "disagrees" | "still_open";
export type Line = { kind: "arrived"; line: ArrivedLine } | { kind: "disagree"; line: DisagreeLine; section: SectionKey };
export interface Section {
  key: SectionKey;
  title: string;
  /** small words after the title: "2 new", "most material" */
  note: string;
  lines: Line[];
}

export const MAX_DISAGREES = 5;
export const MAX_OPEN = 3;
export const LATER_DAYS = 3;

/** PURE. The sections in their fixed order, empty ones left out, each id in one place only. */
export function sectionsOf(b: Briefing): Section[] {
  const seen = new Set<string>();
  const take = <T extends { id: string }>(xs: T[], max = Infinity) => {
    const out: T[] = [];
    for (const x of xs) {
      if (seen.has(x.id) || out.length >= max) continue;
      seen.add(x.id);
      out.push(x);
    }
    return out;
  };
  for (const x of [...(b.earlier?.arrived ?? []), ...(b.earlier?.disagrees ?? [])]) seen.add(x.id);
  const arrived = take(firstBriefingArrived(b));
  const disagrees = take(b.disagrees, MAX_DISAGREES);
  const open = take(b.still_open, MAX_OPEN);
  const out: Section[] = [];
  if (arrived.length) out.push({ key: "arrived", title: "Arrived", note: "", lines: arrived.map((line) => ({ kind: "arrived", line })) });
  if (disagrees.length) out.push({ key: "disagrees", title: "Now disagrees", note: `${disagrees.length} new`, lines: disagrees.map((line) => ({ kind: "disagree", line, section: "disagrees" })) });
  if (open.length) out.push({ key: "still_open", title: "Still open", note: "most material", lines: open.map((line) => ({ kind: "disagree", line, section: "still_open" })) });
  return out;
}

/** PURE (cg164). Before the first "I'm caught up" (no marker) every import so far is new: they
 * are ONE line ("1,251 documents imported between 18 Nov and 21 Nov"), not one line per import.
 * Per-import lines only once there is a marker. */
export function firstBriefingArrived(b: Briefing): ArrivedLine[] {
  if (b.header.since || b.arrived.length < 2) return b.arrived;
  const byTime = [...b.arrived].sort((x, y) => (x.at < y.at ? -1 : x.at > y.at ? 1 : 0));
  const count = byTime.reduce((n, a) => n + a.count, 0);
  return [{ id: byTime[0].id, count, at: byTime[byTime.length - 1].at, from: "", first: byTime[0].at }];
}

/** PURE (cg164). The project's name as it is: "ProjectLarch" stays "ProjectLarch" (never
 * "Project ProjectLarch"); a name that does not start with "project" reads "Project Larch". */
export function projectTitle(name: string): string {
  const n = (name ?? "").trim();
  if (!n) return "";
  return /^project/i.test(n) ? n : `Project ${n}`;
}

/** PURE. The rail's count: new LINES (an import of 42 documents is one line), not documents. */
export function newLineCount(b: Briefing | null): number {
  if (!b || b.header.state !== "ready") return 0;
  return sectionsOf(b).filter((s) => s.key !== "still_open").reduce((n, s) => n + s.lines.length, 0);
}

/** PURE. Every line id on the page, in reading (and arrow-key) order. */
export function lineOrder(b: Briefing): string[] {
  return sectionsOf(b).flatMap((s) => s.lines.map((l) => l.line.id));
}

/** PURE. Lines in `next` that the page is not showing yet (the "3 new lines (show)" bar). */
export function pendingCount(shown: Briefing | null, next: Briefing | null): number {
  if (!shown || !next) return 0;
  const have = new Set([...lineOrder(shown), ...(shown.earlier?.arrived ?? []).map((a) => a.id), ...(shown.earlier?.disagrees ?? []).map((d) => d.id)]);
  return sectionsOf(next).filter((s) => s.key !== "still_open").flatMap((s) => s.lines).filter((l) => !have.has(l.line.id)).length;
}

/** PURE. What the page shows right after "I'm caught up": new sections fold into `earlier`;
 * Still open is unchanged (a just-folded line stays in Earlier, one place). */
export function foldCaughtUp(b: Briefing, now: Date): Briefing {
  const arrived = b.arrived;
  const disagrees = b.disagrees.slice(0, MAX_DISAGREES);
  return {
    ...b,
    header: { ...b.header, since: now.toISOString() },
    arrived: [],
    disagrees: [],
    earlier: { at: now.toISOString(), arrived, disagrees },
  };
}

export function plural(n: number, one: string, many = one + "s"): string {
  return `${n.toLocaleString("en-GB")} ${n === 1 ? one : many}`;
}

/** PURE. The briefing with every disagreement taken out (the Conflicts feature is switched off,
 * lib/features.ts): no "Now disagrees" or "Still open" lines, no "and N more", no "N possible"
 * link, no judge line, no disagreements in the folded "Earlier" batch. What arrived stays. */
export function withoutConflicts(b: Briefing): Briefing {
  const { judge: _judge, rules_only: _rulesOnly, ...header } = b.header;
  return {
    ...b,
    header,
    disagrees: [],
    still_open: [],
    more_open: 0,
    possible: 0,
    earlier: b.earlier ? { ...b.earlier, disagrees: [] } : null,
  };
}

/** The briefing as a person may see it: whole when Conflicts is shown, else without any disagreement. */
export function visibleBriefing<T extends Briefing | null>(b: T): T {
  return (b && !conflictsShown() ? withoutConflicts(b) : b) as T;
}

/** PURE. "Earlier: 48 documents, 2 disagreements" */
export function earlierText(e: Briefing["earlier"]): string | null {
  if (!e || (!e.arrived.length && !e.disagrees.length)) return null;
  const parts: string[] = [];
  const docs = e.arrived.reduce((n, a) => n + a.count, 0);
  if (docs) parts.push(plural(docs, "document"));
  if (e.disagrees.length) parts.push(plural(e.disagrees.length, "disagreement"));
  return `Earlier: ${parts.join(", ")}`;
}

const DAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** PURE. "27 Nov" (local time) */
export function dayText(iso: string | null | undefined): string {
  const d = iso ? new Date(iso) : null;
  if (!d || isNaN(d.getTime())) return "";
  return `${d.getDate()} ${MONTHS[d.getMonth()]}`;
}
/** PURE. "Fri 27 Nov" */
export function weekdayText(iso: string | null | undefined): string {
  const d = iso ? new Date(iso) : null;
  if (!d || isNaN(d.getTime())) return "";
  return `${DAYS[d.getDay()]} ${dayText(iso)}`;
}
/** PURE. "11:20" */
export function clockText(iso: string | null | undefined): string {
  const d = iso ? new Date(iso) : null;
  if (!d || isNaN(d.getTime())) return "";
  return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

/** PURE. "Since Fri 27 Nov · based on 666 of 803 documents, as of 11:20" (coverage always stated) */
export function headerLine(h: BriefingHeader, now: Date = new Date()): string {
  const since = h.since ? `Since ${weekdayText(h.since)}` : "Everything so far";
  const { read, total } = h.coverage;
  const cover = read >= total ? `based on all ${plural(total, "document")}` : `based on ${read.toLocaleString("en-GB")} of ${plural(total, "document")}`;
  const part = h.coverage.partial ? ` (${h.coverage.partial.toLocaleString("en-GB")} read in part)` : "";
  return `${since} · ${cover}${part}, as of ${asOfText(h.as_of, now)}`;
}

/** PURE (cg166). While the engine shows its last saved briefing and a newer one is being prepared
 * (right after an update the disagreements are re-checked first, which can take minutes on a large
 * project), one quiet line says so instead of the page going blank. */
export function updatingText(b: Briefing): string | null {
  if (!b.index_pending || b.header.state !== "ready") return null;
  return "Updating: this is the last briefing; a newer one appears here on its own.";
}

/** PURE (cg164). "13:52" today; "30 Nov, 13:52" on any other day (an older view must not read as
 * today's). */
export function asOfText(iso: string | null | undefined, now: Date = new Date()): string {
  const d = iso ? new Date(iso) : null;
  if (!d || isNaN(d.getTime())) return "";
  const today = d.getFullYear() === now.getFullYear() && d.getMonth() === now.getMonth() && d.getDate() === now.getDate();
  return today ? clockText(iso) : `${dayText(iso)}, ${clockText(iso)}`;
}

/** PURE (cg164). The ONE quiet line about the judge's work, or null. While the judge is on it is
 * the only disagreement text besides the confirmed lines (no "N possible" count): "Checking 30
 * possible disagreements: 12 done" while it runs; "Checked 30 of 226 possible disagreements: none
 * confirmed so far" when nothing is confirmed; "Checked 30 of 226 possible disagreements" else. */
export function judgeText(b: Briefing): string | null {
  const j = b.header.judge;
  if (!j || b.header.rules_only || b.header.state !== "ready") return null;
  if (j.running && j.run && j.run.of > 0) return `Checking ${plural(j.run.of, "possible disagreement")}: ${j.run.done.toLocaleString("en-GB")} done`;
  if (j.checked <= 0) return null;
  const confirmed = b.disagrees.length + b.still_open.length + b.more_open + (b.earlier?.disagrees.length ?? 0);
  const head = `Checked ${j.checked.toLocaleString("en-GB")} of ${plural(j.of, "possible disagreement")}`;
  return confirmed ? head : `${head}: none confirmed so far`;
}

/** PURE (cg164b). The judge has candidates it has not read yet (or is reading now): the page must
 * not say "nothing open" — only that nothing is confirmed so far. */
export function stillChecking(b: Briefing): boolean {
  const j = b.header.judge;
  return !!j && !b.header.rules_only && (j.running || j.checked < j.of);
}

/** PURE (cg164). The "N possible" link only in a rules-only briefing; with the judge on, the
 * possible count is not a finding and is never shown (judgeText says how far it got). */
export function showPossible(b: Briefing): boolean {
  return b.possible > 0 && !b.header.judge && !!b.header.rules_only;
}

/** PURE. "42 documents on 28 Nov · data room folder 8.3" */
export function arrivedText(a: ArrivedLine): { lead: string; from: string } {
  if (a.first) {
    const d0 = dayText(a.first);
    const d1 = dayText(a.at);
    return { lead: d0 === d1 ? `${plural(a.count, "document")} imported on ${d1}` : `${plural(a.count, "document")} imported between ${d0} and ${d1}`, from: a.from };
  }
  return { lead: `${plural(a.count, "document")} on ${dayText(a.at)}`, from: a.from };
}

/** PURE. "Reading 137 more files. This page covers the 666 already read." */
export function workingText(w: Briefing["working"]): string | null {
  if (!w || w.read >= w.total) return null;
  const left = w.total - w.read;
  return `Reading ${plural(left, "more file")}. This page covers the ${w.read.toLocaleString("en-GB")} already read.`;
}

/** PURE. "Separation Playbook, p.14" */
export function sourceText(s: Side): string {
  return s.where ? `${s.document}, ${s.where}` : s.document;
}

/** PURE. The side letter shown beside a value (never colour alone). */
export function sideLetter(i: number): string {
  return String.fromCharCode(65 + i);
}

/** PURE. "open since 12 Nov" / "back: a new document disagrees" */
export function sinceText(l: DisagreeLine): string {
  if (l.returned === "back") return "back: a new document disagrees";
  if (l.returned === "later") return "back from Later";
  return `open since ${dayText(l.since)}`;
}

/** PURE. The date a Later line comes back. */
export function laterUntil(now: Date): string {
  return new Date(now.getTime() + LATER_DAYS * 86_400_000).toISOString();
}

/** PURE. The opening screen of a project: Overview (cg171; it was Briefing) when it has documents, else Documents. */
export function openingScreen(documents: number | null | undefined): Screen {
  return documents && documents > 0 ? "overview" : "library";
}

/** PURE. The settle choices for a line: each side, then "both are right". */
export function settleChoices(l: Pick<DisagreeLine, "sides">): { answer: "a" | "b" | "both"; label: string; keep?: string }[] {
  const out: { answer: "a" | "b" | "both"; label: string; keep?: string }[] = l.sides.slice(0, 2).map((s, i) => ({ answer: i === 0 ? "a" : "b", label: `${sideLetter(i)} is right`, keep: s.value }));
  out.push({ answer: "both", label: "Both are right" });
  return out;
}

/** PURE. What was saved, in the person's own terms, for the confirmation shown after Save:
 * "Saved: both are right. Your reason: …" / "Saved: A is right (up to 12 months)." */
export function settledText(l: Pick<DisagreeLine, "sides">, answer: "a" | "b" | "both", reason?: string): string {
  const r = (reason ?? "").trim();
  const what = answer === "both"
    ? "both are right"
    : `${sideLetter(answer === "a" ? 0 : 1)} is right (${l.sides[answer === "a" ? 0 : 1]?.value ?? ""})`;
  return r ? `Saved: ${what}. Your reason: ${r.slice(0, 400)}` : `Saved: ${what}.`;
}

/** PURE. The conflicts check request a Settle sends (the same record as resolving in Findings). */
export function settleRequest(l: DisagreeLine, answer: "a" | "b" | "both", reason?: string) {
  const req: { entity_id: string; aspect: string; answer: string; keep_value?: string; note?: string } = { entity_id: l.entity_id, aspect: l.aspect, answer };
  if (answer !== "both") req.keep_value = l.sides[answer === "a" ? 0 : 1]?.value;
  const r = (reason ?? "").trim();
  if (r) req.note = r.slice(0, 400);
  return req;
}

/** PURE. Remove one line wherever it is (Later, Settle). */
export function withoutLine(b: Briefing, id: string): Briefing {
  return { ...b, arrived: b.arrived.filter((x) => x.id !== id), disagrees: b.disagrees.filter((x) => x.id !== id), still_open: b.still_open.filter((x) => x.id !== id) };
}
