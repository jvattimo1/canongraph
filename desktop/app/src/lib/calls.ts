// cg50 — Calls (engine: canongraph/calls). A call is a document with speakers and minutes: imported
// like any file (Zoom / Teams / Meet / Otter / Fireflies exports — .vtt .srt .docx .txt .json), listed
// here with who was on it, readable turn by turn, and digested (what was stated, decided, promised,
// and where it differs from a document). Every line the engine sends carries its minute; this
// module types the shapes and holds the PURE helpers the screen draws from.

import { call } from "./api";
import { plural } from "./format";
import { conflictsShown } from "./features";

export interface CallParticipant {
  name: string;
  email?: string;
  org?: string;
  /** "exact": the name is an existing person's name or alias; "ambiguous": two people share it */
  match: "exact" | "ambiguous" | null;
  entity_id: string | null;
  org_domain?: string;
  org_entity_id?: string;
}

export interface CallRow {
  doc_id: string;
  source?: string | null;
  title: string;
  format?: string | null;
  started_at?: string | null;
  date?: string | null;
  date_day?: string | null;
  date_basis?: string | null;
  duration_s?: number | null;
  platform?: string | null;
  turns?: number | null;
  speakers?: number | null;
  timed?: boolean;
  participants: CallParticipant[];
  /** a call made from a recording: the speakers with the names a person gave them (cg52) */
  audio?: { engine?: string | null; diarized?: boolean; diarized_until_s?: number | null; speakers: { label: string; name: string | null }[]; renames?: number } | null;
  /** a recording-made call that is not a good fit for the 1200-byte meta: partial label (calendar / speech at the start) */
  partial?: string | null;
  /** cg208: a call an AI app brought in from another platform */
  /** cg291: a file the person said is a call, though it read like an agenda */
  at_your_word?: boolean;
  /** cg378: a call made from a recording file, which the person may treat as a document (the engine says so) */
  can_treat_as_document?: boolean;
  imported_from?: { platform?: string | null; url?: string | null; id?: string | null } | null;
}

/** cg323: what the background re-check moved out of the calls and the person has not yet seen */
export interface RecheckNotice {
  moved: { doc_id: string; name: string; project: string | null; can_undo?: boolean }[];
  line: string | null;
}

export interface CallLine {
  n: number;
  /** "12:34", or "turn 7" for a transcript that carries no times */
  ts: string;
  start_s: number | null;
  speaker: string;
  text: string;
  /** the citation: "12:34 · Dana Kline" */
  locator: string;
}

export interface CallDetail extends CallRow {
  lines: CallLine[];
  turns_total: number;
  more: number;
  /** calls2b: notes typed during a recorded call */
  notes?: { ts: string; at_s: number | null; text: string }[];
  /** calls2b: a live recording: who "me" is, whether the person said they told the others */
  recording?: { session?: string; me?: string; consent_told?: boolean; layout?: string; notes?: number; system_audio?: boolean } | null;
  /** cg81: the voices with the names suggested for them (what was said, a remembered voice) */
  voices?: SpeakerRow[];
  /** cg208: the OTHER platform's own summary and action items (never CanonGraph's) */
  imported_summary?: ImportedSummary | null;
  /** cg211: the project it is filed in (null = not filed), and the kept-call job when it waits to be filed */
  project?: string | null;
  job_id?: string | null;
  suggestions?: SortSuggestion[];
}

export interface ImportedSummary {
  platform: string;
  text?: string | null;
  action_items?: { text: string; owner?: string; due?: string }[];
}

export interface DigestFigure {
  measure: string;
  label: string;
  unit: string;
  value: number;
  text: string;
  speaker: string;
  ts: string;
  locator: string;
  quote: string;
  from_document?: boolean;
}
export interface DigestCue { text: string; speaker: string; ts: string; locator: string; owner?: string | null; due?: string | null }
export interface DigestDifference {
  measure: string;
  label: string;
  call: { value: number; text: string; speaker: string; ts: string; locator: string; quote: string; period?: string };
  document: { doc_id: string; document: string; date?: string | null; locator?: string | null; text: string; quote?: string; period?: string };
  /** the pair is one a speech model produces: a dropped point, or -teen for -ty */
  may_be_misheard?: boolean;
  /** cg81: the document's figure was looked up in the document itself */
  verified?: boolean;
  status?: "verified" | "unverified";
  check?: string;
}
/** cg81: the same measure said over a different period (or a change against a level): shown, NOT a conflict */
export interface DigestPeriodNote {
  label: string;
  why: string;
  call: { text: string; ts: string; speaker: string; locator: string; period: string };
  document: { doc_id: string; document: string; locator?: string | null; text: string; period: string };
}
export interface CallDigest {
  doc_id: string;
  figures: DigestFigure[];
  figures_total: number;
  decisions: DigestCue[];
  action_items: DigestCue[];
  differences: DigestDifference[];
  unverified?: DigestDifference[];
  different_period?: DigestPeriodNote[];
  agree: number;
  counts: { figures: number; decisions: number; action_items: number; differences: number };
}

// ── cg52: recordings (audio / video) transcribed on this Mac ─────────────────────────────────────
export type JobState = "queued" | "waiting_memory" | "transcribing" | "saving" | "done" | "failed" | "cancelled" | "to_sort";
export interface TranscribeJob {
  id: string;
  name: string;
  state: JobState;
  progress: number;
  stage: string;
  error?: string | null;
  code?: string | null;
  created_at: number;
  doc_id?: string | null;
  audio_s?: number | null;
  x_realtime?: number | null;
  speakers?: number | null;
  kept_audio?: string | null;
  /** the memory this recording goes into; the queue itself is shared by the whole Mac */
  profile?: string | null;
  /** cg154: queued with no project ("Decide later"); it waits under To sort until filed */
  unsorted?: boolean;
  /** cg154: the projects it has been filed in, in filing order */
  filed?: FiledIn[];
  /** cg154: the projects it looks like it belongs to, best first (at most 3); never acted on alone */
  suggestions?: SortSuggestion[];
  /** a live recording's session id */
  session?: string | null;
  /** who was on it, when the engine sends it (not in the cg154 contract yet) */
  people?: string[] | null;
}
export interface FiledIn { project: string; doc_id: string; at: number }
export interface SortSuggestion { project: string; score: number; reasons: string[] }
export interface FileResult { project: string; ok: boolean; doc_id?: string; already?: boolean; code?: string; error?: string }
export interface TranscriptionStatus {
  installed: boolean;
  enabled: boolean;
  keep_audio: boolean;
  download_bytes: number;
  installed_bytes: number;
  models: { key: string; name: string; bytes: number }[];
  memory: { ok: boolean; available_gb: number | null; needed_gb: number };
  licences: { component: string; licence: string; url: string; attribution_required: boolean }[];
  attribution: string;
  download: { state: "idle" | "downloading" | "failed"; progress: number; stage: string; error: string | null; code: string | null };
  jobs: TranscribeJob[];
  audio_formats: string[];
}
export interface NameSuggestion { name: string; conf: number; why: string; ts?: number | null }
export interface SpeakerRow {
  label: string; name: string | null; turns: number; seconds: number; match: "exact" | "ambiguous" | null; entity_id: string | null;
  /** cg81: names suggested for an unnamed voice, surest first */
  suggestions?: NameSuggestion[];
}
export interface SpeakersReply { doc_id: string; speakers: SpeakerRow[]; history: { at: number; label: string; from: string | null; to: string | null }[] }

export const callsApi = {
  transcription: () => call<TranscriptionStatus>("/api/v1/calls/transcription"),
  setTranscription: (body: { enabled?: boolean; keep_audio?: boolean; cancel_download?: boolean }) =>
    call<TranscriptionStatus>("/api/v1/calls/transcription", body),
  removeModels: () => call<TranscriptionStatus>("/api/v1/calls/transcription/remove", {}),
  transcribe: (paths: string[], unsorted = false) =>
    call<{ queued: TranscribeJob[]; refused: { path: string; reason: string }[] }>("/api/v1/calls/transcribe", unsorted ? { paths, unsorted: true } : { paths }),
  // cg154/155: calls recorded with no project, sorted into projects afterwards (whole Mac)
  jobs: () => call<{ jobs: TranscribeJob[]; to_sort: number }>("/api/v1/calls/jobs"),
  fileJob: (id: string, projects: string[]) =>
    call<{ job: TranscribeJob; results: FileResult[] }>(`/api/v1/calls/jobs/${encodeURIComponent(id)}/file`, { projects }),
  unfileJob: (id: string, project: string) =>
    call<{ job: TranscribeJob; removed: { project: string; doc_id: string } }>(`/api/v1/calls/jobs/${encodeURIComponent(id)}/unfile`, { project }),
  suggestJob: (id: string) => call<{ job: TranscribeJob }>(`/api/v1/calls/jobs/${encodeURIComponent(id)}/suggest`, {}),
  discardJob: (id: string) => call<{ discarded: boolean }>(`/api/v1/calls/jobs/${encodeURIComponent(id)}/discard`, {}),
  jobAction: (action: "cancel" | "retry" | "clear", id?: string) =>
    call<{ job?: TranscribeJob; cleared?: number; cancelled?: boolean }>("/api/v1/calls/transcribe/job", { action, id }),
  // cg208: "this is not a call" (the file stays as a document), and taking it back
  // `title` is only for the native confirmation's sentence (confirm.rs); the engine acts on `id`
  /** cg221: the id only. The native question names no call (the shell shows a fixed sentence), so the page sends no title. */
  /** cg281: a call of another project than the open one is named with that project; the engine acts there. */
  notACall: (id: string, project: string | null = null) =>
    call<{ doc_id: string; is_call: false; undo: boolean }>("/api/v1/calls/not-a-call", project ? { id, project } : { id }),
  undoNotACall: (id: string, project: string | null = null) =>
    call<{ doc_id: string; restored: boolean }>("/api/v1/calls/not-a-call/undo", project ? { id, project } : { id }),
  /** cg323: documents the reader no longer takes for calls, moved back by the app; the line is said once. */
  recheck: () => call<RecheckNotice>("/api/v1/calls/recheck"),
  /** cg331: also what the person already dismissed, so a document row can still say "This is a call" */
  recheckAll: () => call<RecheckNotice>("/api/v1/calls/recheck?all=1"),
  recheckSeen: () => call<RecheckNotice>("/api/v1/calls/recheck/dismiss", {}),
  recheckUndo: (id: string, project: string | null = null) =>
    call<{ doc_id: string; restored: boolean }>("/api/v1/calls/recheck/undo", project ? { id, project } : { id }),
  /** cg291: the person says a file refused as an agenda IS a call. Only their click on the page sends it. */
  importAnyway: (path: string, id: string | null = null, project: string | null = null) =>
    call<{ doc_id: string; at_your_word: true }>("/api/v1/calls/import-anyway", { path, ...(id ? { id } : {}), ...(project ? { project } : {}) }),
  /** cg378: a recording that came with documents is a document; the person's click reads it as a call. */
  treatAsCall: (id: string, project: string | null = null) =>
    call<{ doc_id: string; is_call: boolean }>("/api/v1/calls/treat-as-call", project ? { id, project } : { id }),
  /** cg378: and back. A plain switch: nothing is deleted. */
  treatAsDocument: (id: string, project: string | null = null) =>
    call<{ doc_id: string; is_call: boolean }>("/api/v1/calls/treat-as-document", project ? { id, project } : { id }),
  speakers: (id: string, project: string | null = null) =>
    call<SpeakersReply>(`/api/v1/calls/speakers?id=${encodeURIComponent(id)}${project ? `&project=${encodeURIComponent(project)}` : ""}`),
  nameSpeaker: (id: string, label: string, name: string, project: string | null = null) =>
    call<{ doc_id: string; label: string; name: string | null; match: "exact" | "ambiguous" | null; speakers: SpeakerRow[] }>(
      "/api/v1/calls/speakers", project ? { id, label, name, project } : { id, label, name }),
  list: (query = "", limit = 200) =>
    call<{ calls: CallRow[]; total: number }>(`/api/v1/calls?limit=${limit}${query ? `&query=${encodeURIComponent(query)}` : ""}`),
  get: (id: string, range = "", maxTurns = 2000, project: string | null = null) =>
    call<CallDetail>(`/api/v1/calls/get?id=${encodeURIComponent(id)}&max_turns=${maxTurns}${range ? `&range=${encodeURIComponent(range)}` : ""}${project ? `&project=${encodeURIComponent(project)}` : ""}`),
  digest: (id: string, project: string | null = null) =>
    call<CallDigest>(`/api/v1/calls/digest?id=${encodeURIComponent(id)}${project ? `&project=${encodeURIComponent(project)}` : ""}`),
};

/** PURE. The call's title, else its file name without the extension, else "Call". */
export function callTitle(c: Pick<CallRow, "title" | "doc_id"> | null | undefined): string {
  const t = (c?.title ?? "").trim();
  if (t) return t;
  const stem = String(c?.doc_id ?? "").split(/[\\/]/).pop()?.replace(/\.[A-Za-z0-9]{1,5}$/, "").trim();
  return stem || "Call";
}

/** PURE. 2832 -> "47 min"; 3900 -> "1 h 5 min"; under a minute -> "under a minute"; none -> "". */
export function durationText(sec: number | null | undefined): string {
  if (typeof sec !== "number" || !isFinite(sec) || sec <= 0) return "";
  if (sec < 60) return "under a minute";
  const m = Math.round(sec / 60);
  if (m < 60) return `${m} min`;
  const h = Math.floor(m / 60);
  const r = m % 60;
  return r ? `${h} h ${r} min` : `${h} h`;
}

/** PURE. "Dana Kline, Marcus Webb and 1 more" (at most `max` names). */
export function participantsText(c: Pick<CallRow, "participants">, max = 3): string {
  const names = (c.participants ?? []).map((p) => p.name).filter(Boolean);
  if (!names.length) return "";
  const shown = names.slice(0, max);
  const rest = names.length - shown.length;
  return rest > 0 ? `${shown.join(", ")} and ${rest} more` : shown.join(", ");
}

/** PURE. Where a call came from: the platform it was imported from, else its own platform label. */
export function sourceText(c: Pick<CallRow, "platform" | "imported_from">): string {
  return (c.imported_from?.platform ?? "").trim() || (c.platform ?? "").trim();
}

/** PURE. "47 min · Zoom · 3 speakers" — what is known, in the order a person scans. */
export function metaText(c: CallRow): string {
  return [durationText(c.duration_s), sourceText(c), c.speakers ? plural(c.speakers, "speaker") : ""].filter(Boolean).join(" · ");
}

/** PURE. A link worth showing: web links only (nothing else is ever made clickable). */
export function safeLink(url: string | null | undefined): string | null {
  const u = (url ?? "").trim();
  return /^https?:\/\/[^\s"'<>]+$/i.test(u) ? u : null;
}

/** PURE. "Imported from Notion" with the page link when there is one; null for a call that was not imported. */
export function importedLine(c: Pick<CallRow, "imported_from">): { text: string; url: string | null } | null {
  const f = c.imported_from;
  const platform = (f?.platform ?? "").trim();
  if (!f || !platform) return null;
  return { text: `Imported from ${platform}`, url: safeLink(f.url) };
}

/** PURE. The heading of another platform's own summary: theirs, never presented as CanonGraph's. */
export function theirSummaryTitle(s: Pick<ImportedSummary, "platform">): string {
  return `Summary from ${s.platform}`;
}

/** PURE. A stable colour slot (0..5) per speaker, in order of first appearance. */
export function speakerSlots(lines: Pick<CallLine, "speaker">[]): Map<string, number> {
  const out = new Map<string, number>();
  for (const l of lines) if (!out.has(l.speaker)) out.set(l.speaker, out.size % 6);
  return out;
}

export interface Turn { speaker: string; ts: string; start_s: number | null; first: number; lines: CallLine[] }

/** PURE. Consecutive lines of one speaker drawn as one turn (each line keeps its own minute). */
export function groupTurns(lines: CallLine[]): Turn[] {
  const out: Turn[] = [];
  for (const l of lines) {
    const last = out[out.length - 1];
    if (last && last.speaker === l.speaker) last.lines.push(l);
    else out.push({ speaker: l.speaker, ts: l.ts, start_s: l.start_s, first: l.n, lines: [l] });
  }
  return out;
}

/** PURE. The sentence for a difference: both sides, neither said to be right. */
export function differenceText(d: DigestDifference): string {
  const per = (p?: string) => (p && p !== "no period stated" ? ` (${p})` : "");
  return `Said on the call by ${d.call.speaker}: ${d.label} ${d.call.text}${per(d.call.period)}; ${d.document.document} says ${d.document.text}${per(d.document.period)}. ${d.may_be_misheard ? "This may be a transcription slip, so check the recording. " : ""}The document stands until confirmed.`;
}

/** PURE. A same-measure pair that was NOT compared, and why, in words. */
export function periodNoteText(n: DigestPeriodNote): string {
  return `${n.label}: ${n.call.speaker} said ${n.call.text} (${n.call.period}); ${n.document.document} has ${n.document.text} (${n.document.period}). ${n.why.charAt(0).toUpperCase() + n.why.slice(1)}${conflictsShown() ? " — not a conflict" : ""}.`;
}

/** PURE. "85%" for a suggestion's confidence. */
export function confText(c: number): string {
  return `${Math.round(Math.max(0, Math.min(1, c)) * 100)}%`;
}

/** PURE. The digest has nothing to show. */
export function digestEmpty(d: CallDigest | null | undefined): boolean {
  if (!d) return true;
  return !d.figures.length && !d.decisions.length && !d.action_items.length && !(conflictsShown() && d.differences.length);
}

/** PURE. A line that matches the search box (case-insensitive over speaker and words). */
export function lineMatches(l: CallLine, q: string): boolean {
  const s = q.trim().toLowerCase();
  return !!s && (l.text.toLowerCase().includes(s) || l.speaker.toLowerCase().includes(s));
}

/** PURE. The engine's undated call reads "Undated", never a guess from the file. */
export function dateText(c: Pick<CallRow, "date">): string {
  return c.date?.trim() || "Undated";
}

/** PURE. The call whose id this is (a What changed citation opens calls, not the library). */
export function isCallId(id: string | null | undefined, calls: Pick<CallRow, "doc_id">[]): boolean {
  return !!id && calls.some((c) => c.doc_id === id);
}

// ── cg52 pure helpers ─────────────────────────────────────────────────────────────────────────────

const AUDIO_EXT = /\.(m4a|mp3|wav|aac|aif|aiff|caf|flac|mp4|mov|m4v|webm|ogg|opus)$/i;

/** PURE. A recording (audio or video) rather than a transcript or document. */
export function isRecordingName(name: string): boolean {
  return AUDIO_EXT.test(name ?? "");
}

/** PURE. 530_000_000 -> "530 MB"; 1.2e9 -> "1.2 GB". */
export function bytesText(n: number): string {
  if (!isFinite(n) || n <= 0) return "";
  return n >= 1e9 ? `${(n / 1e9).toFixed(1)} GB` : `${Math.round(n / 1e6)} MB`;
}

export function jobActive(j: Pick<TranscribeJob, "state">): boolean {
  return j.state === "queued" || j.state === "waiting_memory" || j.state === "transcribing" || j.state === "saving";
}

/** PURE. The sentence beside a job's bar: what it is doing now, in words. */
export function jobLine(j: TranscribeJob): string {
  switch (j.state) {
    case "queued": return "Waiting its turn";
    case "waiting_memory": return j.stage || "Waiting for memory";
    case "transcribing": return `${j.stage || "Transcribing"} · ${Math.round((j.progress ?? 0) * 100)}%`;
    case "saving": return "Adding it to your project";
    case "done": {
      const bits = [j.speakers ? plural(j.speakers, "speaker") : "", j.audio_s ? durationText(j.audio_s) : ""].filter(Boolean);
      return bits.length ? `Done · ${bits.join(" · ")}` : "Done";
    }
    case "cancelled": return "Cancelled";
    case "failed": return j.error || "Could not be transcribed";
    case "to_sort": return "Waiting to be sorted";
  }
}

/** PURE. Sorted for the queue strip: running first, then waiting, then finished (newest first). */
export function jobsOrdered(jobs: TranscribeJob[]): TranscribeJob[] {
  const rank = (j: TranscribeJob) => (j.state === "transcribing" || j.state === "saving" ? 0 : jobActive(j) ? 1 : 2);
  return [...jobs].sort((a, b) => rank(a) - rank(b) || (rank(a) === 1 ? a.created_at - b.created_at : b.created_at - a.created_at));
}

/** PURE. What the Recordings box shows in this memory. The engine keeps one queue for the Mac, so a
 *  finished recording stays with its own memory; running work stays visible everywhere, since it
 *  holds the one transcription slot. A job that cannot be placed is shown rather than lost. */
export function jobsForMemory(jobs: TranscribeJob[], active: string | null | undefined): TranscribeJob[] {
  // cg155: a finished "Decide later" call lives under To sort / Filed, not in this box
  return jobs.filter((j) => !(j.unsorted && !jobActive(j) && j.state !== "failed" && j.state !== "cancelled"))
    .filter((j) => !active || !j.profile || j.profile === active || jobActive(j));
}

/** PURE. "Going to <memory>" for a running job bound for another memory, else nothing. */
export function jobDestination(j: TranscribeJob, active: string | null | undefined): string | null {
  if (j.unsorted && jobActive(j)) return "Will wait in To sort";
  return active && j.profile && j.profile !== active ? `Going to ${j.profile}` : null;
}

// ── cg155: To sort and Filed ─────────────────────────────────────────────────────────────────────

/** PURE. The whole-Mac sorting list: calls waiting to be filed (newest first), and calls that were
 *  recorded with no project and have since been filed (newest first). Calls recorded straight into
 *  a project are not here: they are in that project's list and cannot be re-sorted. */
export function splitSorting(jobs: TranscribeJob[]): { toSort: TranscribeJob[]; filed: TranscribeJob[] } {
  const newest = (a: TranscribeJob, b: TranscribeJob) => (b.created_at ?? 0) - (a.created_at ?? 0);
  const toSort = jobs.filter((j) => j.state === "to_sort").sort(newest);
  const filed = jobs.filter((j) => j.unsorted && j.state === "done" && (j.filed?.length ?? 0) > 0).sort(newest);
  return { toSort, filed };
}

/** PURE. How many calls wait to be sorted (the rail's count). */
export function toSortCount(jobs: TranscribeJob[]): number {
  return jobs.filter((j) => j.state === "to_sort").length;
}

const NAME_DAY = /^(\d{4}-\d{2}-\d{2})\s+/;

/** PURE. A sorting row's title: the job name without its leading day, its " · 14.03" start time
 *  and a recording's file extension. "2026-11-18 Call with Nora Vance · 14.03" -> "Call with Nora Vance". */
export function sortTitle(j: Pick<TranscribeJob, "name">): string {
  const t = String(j.name ?? "").replace(NAME_DAY, "").replace(/\s+·\s+\d{2}\.\d{2}$/, "").replace(AUDIO_EXT, "").trim();
  return t || "Call";
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** PURE. "18 Nov 2026": the day in the name when it has one, else the day it was queued. */
export function sortDate(j: Pick<TranscribeJob, "name" | "created_at">): string {
  const m = NAME_DAY.exec(String(j.name ?? ""));
  let y: number, mo: number, d: number;
  if (m) {
    [y, mo, d] = m[1].split("-").map(Number);
  } else if (j.created_at) {
    const dt = new Date(j.created_at * 1000);
    [y, mo, d] = [dt.getFullYear(), dt.getMonth() + 1, dt.getDate()];
  } else return "";
  return mo >= 1 && mo <= 12 ? `${d} ${MONTHS[mo - 1]} ${y}` : "";
}

/** PURE. "18 Nov 2026 · 34 min · Nora Vance, Ilan Brook" (or "· 2 speakers" when names are not known). */
export function sortMeta(j: TranscribeJob): string {
  const who = (j.people ?? []).filter(Boolean);
  const people = who.length ? (who.length > 3 ? `${who.slice(0, 3).join(", ")} and ${who.length - 3} more` : who.join(", "))
    : j.speakers ? plural(j.speakers, "speaker") : "";
  return [sortDate(j), durationText(j.audio_s), people].filter(Boolean).join(" · ");
}

/** PURE. The suggestion a row offers: the best one whose project still exists (and that the call is
 *  not already in), with its first reason. Null means "no suggestion": only "Choose project…". */
export function topSuggestion(j: TranscribeJob, projects: string[]): { project: string; reason: string } | null {
  const have = new Set(projects);
  const inAlready = new Set((j.filed ?? []).map((f) => f.project));
  const s = (j.suggestions ?? []).find((x) => x && x.score > 0 && have.has(x.project) && !inAlready.has(x.project));
  return s ? { project: s.project, reason: s.reasons?.[0] ?? "" } : null;
}

/** PURE. The projects a call is filed in, by name. */
export function filedProjects(j: Pick<TranscribeJob, "filed">): string[] {
  return (j.filed ?? []).map((f) => f.project);
}

const FILE_REASON: Record<string, string> = {
  no_such_project: "there is no project by that name any more",
  import_failed: "the transcript could not be added",
  not_ready: "it has not finished transcribing",
  transcript_lost: "its transcript is no longer on this Mac",
};

/** PURE. One plain sentence for a `file` answer: "Filed in A and B. Could not file in C: <reason>." */
export function fileResultText(results: FileResult[]): string {
  const ok = results.filter((r) => r.ok).map((r) => r.project);
  const bad = results.filter((r) => !r.ok);
  const list = (xs: string[]) => (xs.length <= 1 ? xs.join("") : `${xs.slice(0, -1).join(", ")} and ${xs[xs.length - 1]}`);
  const parts: string[] = [];
  if (ok.length) parts.push(`Filed in ${list(ok)}.`);
  for (const r of bad) parts.push(`Could not file in ${r.project}: ${(r.code && FILE_REASON[r.code]) || r.error || "it did not work"}.`);
  return parts.join(" ") || "Nothing was filed.";
}

/** PURE. "Speaker 2" is a label the separation made up; a person's name is not. */
export function isGenericSpeaker(name: string): boolean {
  return /^speaker \d+$/i.test((name ?? "").trim());
}

/** PURE. The label ("Speaker 1") behind the name a line shows, from the call's speaker list. */
export function labelOf(speaker: string, audio: CallRow["audio"]): string | null {
  const row = audio?.speakers?.find((x) => x.name === speaker || x.label === speaker);
  return row ? row.label : null;
}
