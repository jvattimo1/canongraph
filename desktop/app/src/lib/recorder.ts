// calls2b — recording a call live. The shell (src-tauri/src/recorder/) captures the microphone and
// the Mac's sound as two tracks in a session folder; the engine transcribes them (near-live while
// recording, in full after stop) and writes the summary. No bot joins the meeting. This module types
// the shapes, wraps the commands and routes, and holds the PURE helpers the screens draw from.

import { call, type ReaderDisclosure, type ReaderId, type ReaderProvider } from "./api";
import { transport } from "./transport";
import type { SummaryView } from "./calllist";

export type Phase = "idle" | "recording" | "paused" | "stopping";
export type LayoutKey = "auto" | "management" | "expert" | "customer" | "internal";

export const LAYOUTS: { key: LayoutKey; label: string; hint: string }[] = [
  { key: "auto", label: "Auto", hint: "Picks the closest kind of call from what was said" },
  { key: "management", label: "Management call", hint: "Figures and claims to verify against the documents" },
  { key: "expert", label: "Expert call", hint: "Market, competition, pricing and the expert's view" },
  { key: "customer", label: "Customer reference", hint: "Why they bought, satisfaction, switching, renewal" },
  { key: "internal", label: "Internal / IC discussion", hint: "Positions, decisions, owners and next steps" },
];

export interface TrackStatus {
  running: boolean;
  level: number;
  heard: boolean;
  device: string | null;
  error: string | null;
  /** seconds of exact silence while another app plays sound (the track runs but hears nothing); null = none */
  silent_s?: number | null;
  /** cg212: "Mute my side": the microphone track is written as silence (the mic track only) */
  muted?: boolean;
  seconds: number;
  chunks: number;
  dropped_blocks: number;
}

export interface RecStatus {
  phase: Phase;
  session_id: string | null;
  title: string | null;
  memory: string | null;
  /** cg155: "Decide later": the call goes into no project and waits under Calls › To sort */
  unsorted?: boolean;
  layout: LayoutKey | null;
  consent_told: boolean;
  elapsed_s: number;
  mic: TrackStatus | null;
  system: TrackStatus | null;
  notes: number;
  shortcut: string | null;
  calendar: boolean;
  /** cg81: the people the calendar event of this recording invited (not proof they are on the call) */
  invited?: string[];
  /** cg212: the small floating bar is on screen */
  bar?: boolean;
}

export interface SessionManifest {
  id: string;
  title: string;
  memory: string | null;
  /** cg155: recorded with "Decide later" */
  unsorted?: boolean;
  layout: LayoutKey;
  user_name: string;
  consent_told: boolean;
  attendees: string[];
  local_date: string | null;
  started_at: string;
  stopped_at: string | null;
  state: string;
  duration_s: number;
}

export interface RecNote { id: string; at_s: number; text: string }

export interface Permissions {
  microphone: "granted" | "denied" | "restricted" | "not_determined" | "unknown";
  system_audio: "unknown";
  system_audio_supported: boolean;
  macos: string;
  calendar: "granted" | "denied" | "restricted" | "not_determined" | "write_only" | "unknown";
}

export interface Meeting { id: string; title: string; starts_at: number; attendees: string[] }

export interface LiveSegment { track: "mic" | "system"; speaker: string; start_s: number; end_s: number; text: string }
export interface LiveTranscript {
  session: string;
  state: "starting" | "running" | "waiting_memory" | "unavailable" | "off" | "ended" | "idle";
  note: string | null;
  segments: LiveSegment[];
  segments_total: number;
  behind_chunks: number;
  chunk_secs: number;
}

export interface RecSettings {
  enabled: boolean;
  consent_ack_at: number | null;
  user_name: string;
  live_transcript: boolean;
  shortcut: boolean;
  calendar: boolean;
  mic_offer: boolean;
  /** cg212: the small floating bar while recording (on by default) */
  floating_bar?: boolean;
  /** cg212: ⌃⌥⌘M mutes and unmutes your side from any app (off by default) */
  mute_shortcut?: boolean;
  /** cg244: the four readers with their state */
  providers?: ReaderProvider[];
  /** cg279: each provider's own disclosure, and whether the person has still to agree to it */
  disclosures?: Record<string, ReaderDisclosure & { needs_agreement?: boolean }>;
  command_set?: boolean;
  /** cg279: the ONE choice of who writes summaries, for the whole app */
  writer: WriterChoice;
  /** cg279: calls not yet filed follow that choice; this only says they were turned off before it existed */
  unfiled: { no_model: boolean; daily_limit: number; sent_line?: string };
  /** the background catch-up for older calls is paused */
  summary_catchup_paused?: boolean;
  summary_model: string;
  summary_budget_usd: number;
  keep_audio: boolean;
  transcription: { enabled: boolean; installed: boolean };
  claude: { ready: boolean; why: string | null };
  /** this project's instructions and layout, and "no model for this project" */
  memory: { instructions: string; layout: LayoutKey; no_model: boolean };
  /** every project's "no model", so the Record panel can say what the project a call is filed in will do */
  memory_no_model?: Record<string, boolean>;
  /** the last time a call's text was sent from this memory (counts only) */
  sent?: SentInfo | null;
  sent_line?: string;
  layouts: { key: LayoutKey; label: string }[];
}

/** "claude" is Claude Code (the word older builds wrote); the rest are the other readers' ids */
export type SummaryEngine = "rules" | "claude" | "codex" | "local" | "command";
export const isReader = (e: string | null | undefined): boolean => !!e && e !== "rules";

/** cg279: the one choice. `choice` is what is stored (null = never chosen), `provider` who writes now
 *  (null = the built-in summary), `agreed` the providers whose disclosure the person has accepted. */
export interface WriterChoice { choice: string | null; provider: string | null; source: string; label: string; agreed: string[]; builtin_label: string }
export interface SentInfo { feature: string; at: string; model: string; calls: number; times: number; documents?: number; characters?: number }

export const BUILTIN_LABEL = "Built-in (no model)";
export const CHOOSE_LINE = "A written summary is ready to be made: choose who writes it.";

/** cg279 PURE. Will a model write the summary of a call filed in `memoryName` (the app-wide choice is a
 *  provider, the project does not say no model)? Whether its disclosure was accepted is the engine's. */
export function modelWritesFor(s: Pick<RecSettings, "writer" | "memory" | "memory_no_model"> | null | undefined, memoryName?: string | null): boolean {
  if (!s?.writer?.provider) return false;
  const off = memoryName && s.memory_no_model && memoryName in s.memory_no_model
    ? s.memory_no_model[memoryName] : s.memory?.no_model;
  return !off;
}

/** cg279 PURE. The value the choice select shows: a provider id or "rules". */
export function writerValue(s: Pick<RecSettings, "writer"> | null | undefined): string {
  return s?.writer?.provider ?? "rules";
}

/** cg308 PURE. The model choice for written summaries: two plain options. "haiku" (any small model) is Faster;
 *  anything else the engine holds is Best, the default. */
export type ModelChoice = "best" | "faster";
export const MODEL_CHOICES: { key: ModelChoice; label: string; value: string }[] = [
  { key: "best", label: "Best (default)", value: "sonnet" },
  { key: "faster", label: "Faster", value: "haiku" },
];
export function modelChoice(s: Pick<RecSettings, "summary_model"> | null | undefined): ModelChoice {
  return /haiku|fast/i.test(s?.summary_model ?? "") ? "faster" : "best";
}

/** cg279 PURE. Does choosing `id` first need the person to see its disclosure? */
export function needsAgreement(s: Pick<RecSettings, "disclosures"> | null | undefined, id: string): boolean {
  return !!s?.disclosures?.[id]?.needs_agreement;
}

/** cg279 PURE. The text of a written summary as runs, **bold** marked: shown as text styling, never as markup. */
export function boldParts(text: string | null | undefined): { text: string; bold: boolean }[] {
  const out: { text: string; bold: boolean }[] = [];
  const parts = String(text ?? "").split("**");
  const paired = parts.length % 2 === 1;            // a lone ** is dropped, not shown as bold
  parts.forEach((p, i) => {
    if (p) out.push({ text: p, bold: paired && i % 2 === 1 });
  });
  return out;
}

/** cg81: the document a summary line links to, looked up in the document itself */
export interface SummaryLink { doc_id?: string | null; document?: string | null; locator?: string | null; verified: boolean; status: "verified" | "unverified"; check?: string | null }
export interface SummaryItem { text: string; ts: string; speaker?: string | null; owner?: string | null; due?: string | null; link?: SummaryLink | null }
export interface SummaryFigure { measure: string; value: string; ts: string; speaker?: string | null; text?: string; said?: string }
export interface CallSummaryBody {
  title: string;
  layout: LayoutKey;
  layout_used: LayoutKey;
  overview?: SummaryItem[];
  takeaways?: SummaryItem[];
  /** cg279: written as meeting notes: action items, then context, topics, positions agreed, open questions */
  context?: SummaryItem[];
  positions?: { label: string; text: string; ts: string; speaker?: string | null }[];
  topics?: { heading: string; points: SummaryItem[] }[];
  highlights: SummaryItem[];
  decisions: SummaryItem[];
  action_items: SummaryItem[];
  figures: SummaryFigure[];
  open_questions: SummaryItem[];
  /** cg81: "partial — recording started ~12 min into the meeting" */
  partial?: string | null;
  call_date?: string | null;
  /** cg81: same measure, a different period: shown, not a conflict */
  period_notes?: SummaryItem[];
}
export interface CallSummary {
  doc_id: string;
  engine: SummaryEngine;
  /** cg244: who wrote it, kept on the summary (an older one keeps saying who wrote it) */
  provider_label?: string;
  model: string | null;
  created_at: number | null;
  stored: boolean;
  running?: boolean;
  note?: string | null;
  cost_usd?: number;
  dropped_uncited?: number;
  summary?: CallSummaryBody;
  /** cg211: the one shape the call page reads, whoever wrote the summary */
  view?: SummaryView;
  unfiled?: boolean;
  /** cg279: who writes THIS call's summary, or why a model will not (the call's own project) */
  writer?: CallWriter;
  /** why the last try for a call not yet filed fell back */
  last_error?: string | null;
  /** cg281: how the last "write it again" of this call ended (the engine keeps it while the app runs) */
  last?: WriteOutcome | null;
  /** cg337: the summary as a plain-text email (the engine builds it); empty when there is nothing to send */
  email_text?: string;
}
export interface WriteOutcome { ok: boolean; engine?: SummaryEngine | null; note?: string | null; error?: string | null; at: number }

/** cg285: the write's ending is not known: no answer while it ran, or CanonGraph restarted. */
export const NO_ENDING_LINE = "CanonGraph could not say whether the summary was written again (it may have restarted). The summary shown is the one kept; write it again if it is not the new one.";

/** PURE. One plain sentence on how a "write it again" ended. */
export function writeOutcomeText(o: WriteOutcome | null | undefined, reader: string): { ok: boolean; text: string } {
  // cg285: no ending kept (CanonGraph restarted while it wrote): say so, never "Written again."
  if (!o) return { ok: false, text: NO_ENDING_LINE };
  if (!o.ok) return { ok: false, text: o.error || "The summary could not be written this time. Try again." };
  const who = o.engine === "rules" ? "by the built-in rules" : `by ${reader}`;
  return { ok: true, text: o.note ? `Written again ${who}. ${o.note}` : `Written again ${who}.` };
}

export interface CallWriter {
  will_send: boolean;
  provider: string | null;
  label: string;
  code: "ready" | "built-in" | "needs-choice" | "not-ready" | "no-provider" | "project-off" | "sample" | "waits-for-project";
  /** cg291: a model writes this unfiled call once it is filed (the button still writes at once) */
  waits?: boolean;
  note: string | null;
  choose: boolean;
  retry: boolean;
  disclosure: { provider: string; label: string; receiver: string; text: string; version: string } | null;
  /** cg312: agreed to an OLDER wording and a project's names would now go with the call: the new wording,
   *  shown once (Continue / Use built-in instead); until then summaries are written without them */
  context_notice?: { provider: string; label: string; receiver: string; text: string; version: string } | null;
  builtin_label: string;
}

/** cg312 PURE. Is the new-wording notice to be shown (a model writes now, and nothing else waits on the person)? */
export function showContextNotice(w: Pick<CallWriter, "choose" | "context_notice" | "will_send"> | null | undefined, writing: boolean): boolean {
  return !!w && !!w.context_notice && !w.choose && w.will_send && !writing;
}

/** cg279 PURE. The one button a call's summary offers: "Write summary" for a built-in one a model could
 *  write, "Try again" when it fell back for a reason, "Write it again" for a written one; null when none. */
export function writeButton(data: Pick<CallSummary, "engine" | "writer" | "note" | "running"> | null | undefined): string | null {
  const w = data?.writer;
  if (!data || !w || data.running) return null;
  if (w.choose) return null;                       // the person chooses first (Continue / Use built-in instead)
  if (data.engine !== "rules") return "Write it again";
  if (w.retry || (w.will_send && data.note)) return "Try again";
  return w.will_send ? "Write summary" : null;
}

export interface FinishReply { job: { id: string; state: string; name: string; session?: string }; session: string }

export interface StartArgs {
  title: string;
  memory: string | null;
  /** cg155: "Decide later" (then `memory` is null) */
  unsorted?: boolean;
  layout: LayoutKey;
  user_name: string;
  consent_told: boolean;
  attendees: string[];
  local_date: string;
  /** cg212: open the small floating bar for this recording (default: yes) */
  show_bar?: boolean;
}

// ── the door: Rust commands (capture) and engine routes (transcripts, summaries) ─────────────────

const inv = <T>(cmd: string, args?: Record<string, unknown>) => transport().invoke<T>(cmd, args);

export const recApi = {
  status: () => inv<RecStatus>("cg_rec_status"),
  start: (args: StartArgs) => inv<RecStatus>("cg_rec_start", { args }),
  pause: () => inv<RecStatus>("cg_rec_pause"),
  resume: () => inv<RecStatus>("cg_rec_resume"),
  stop: () => inv<SessionManifest>("cg_rec_stop"),
  update: (args: { title?: string; memory?: string; unsorted?: boolean; layout?: LayoutKey; consent_told?: boolean }) => inv<RecStatus>("cg_rec_update", { args }),
  note: (text: string, at_s?: number) => inv<RecNote>("cg_rec_note", { text, atS: at_s ?? null }),
  noteEdit: (id: string, text: string | null) => inv<RecNote[]>("cg_rec_note_edit", { id, text }),
  notes: () => inv<RecNote[]>("cg_rec_notes"),
  pending: () => inv<SessionManifest[]>("cg_rec_pending"),
  discardLocal: (id: string) => inv<void>("cg_rec_discard", { id }),
  permissions: () => inv<Permissions>("cg_rec_permissions"),
  requestMic: () => inv<Permissions>("cg_rec_request_mic"),
  openSettings: (pane: "microphone" | "system_audio" | "calendars") => inv<void>("cg_rec_open_settings", { pane }),
  shortcut: (enable: boolean) => inv<boolean>("cg_rec_shortcut", { enable }),
  calendar: (enable: boolean) => inv<string>("cg_rec_calendar", { enable }),
  micWatch: (enable: boolean) => inv<void>("cg_rec_mic_watch", { enable }),
  offer: () => inv<Meeting | null>("cg_rec_offer"),
  offerAnswer: (record: boolean) => inv<void>("cg_rec_offer_answer", { record }),
  // cg212: mute my side, the floating bar
  setMicMuted: (muted: boolean) => inv<RecStatus>("cg_rec_set_mic_muted", { muted }),
  muteShortcut: (enable: boolean) => inv<boolean>("cg_rec_mute_shortcut", { enable }),
  bar: (show: boolean) => inv<void>("cg_rec_bar", { show }),
  barDrag: () => inv<void>("cg_rec_bar_drag"),
  barMenu: () => inv<void>("cg_rec_bar_menu"),
  barOpen: () => inv<void>("cg_rec_bar_open"),
  // engine
  settings: () => call<RecSettings>("/api/v1/calls/recording/settings"),
  saveSettings: (body: Partial<Omit<RecSettings, "transcription" | "claude" | "memory" | "layouts" | "memory_no_model" | "sent" | "sent_line" | "unfiled" | "writer" | "disclosures" | "providers">> & { consent_ack?: boolean; instructions?: string; layout?: LayoutKey; summary_writer?: string; memory_no_model?: boolean; unfiled_no_model?: boolean; agreed?: string }) =>
    call<RecSettings>("/api/v1/calls/recording/settings", body),
  live: (session: string) => call<LiveTranscript>("/api/v1/calls/recording/live", { session }),
  finish: (session: string, extra: { title?: string; memory?: string | null; layout?: LayoutKey; unsorted?: boolean } = {}) =>
    call<FinishReply>("/api/v1/calls/recording/finish", { session, ...extra }),
  discard: (session: string) => call<{ discarded: boolean }>("/api/v1/calls/recording/discard", { session }),
  summary: (id: string, project: string | null = null) =>
    call<CallSummary>(`/api/v1/calls/summary?id=${encodeURIComponent(id)}${project ? `&project=${encodeURIComponent(project)}` : ""}`),
  /** `engine` "claude" (the wire word for "a model": whoever the one choice names) or "rules" (the built-in) */
  summarize: (id: string, layout: LayoutKey | null, engine: "rules" | "claude", project: string | null = null) =>
    call<CallSummary>("/api/v1/calls/summary", project ? { id, layout, engine, project } : { id, layout, engine }),
};

// ── PURE helpers ──────────────────────────────────────────────────────────────────────────────────

/** cg155: the project choice's "Decide later" value (no project; sorted afterwards in Calls). */
export const DECIDE_LATER = "";
export const DECIDE_LATER_LABEL = "Decide later";

/** PURE. Where a recording goes, from the project choice: a name, or "Decide later". */
export function destinationOf(choice: string | null | undefined): { memory: string | null; unsorted: boolean } {
  const m = (choice ?? "").trim();
  return m ? { memory: m, unsorted: false } : { memory: null, unsorted: true };
}

/** PURE. What `finish` is told about a stopped recording (the shell's manifest says where it goes). */
export function finishArgs(m: Pick<SessionManifest, "title" | "memory" | "layout" | "unsorted">): { title?: string; memory?: string | null; layout?: LayoutKey; unsorted?: boolean } {
  return m.unsorted ? { title: m.title, memory: null, layout: m.layout, unsorted: true } : { title: m.title, memory: m.memory, layout: m.layout };
}

/** The top-bar recording pill shows while a call records or is paused, on every screen except Calls
 *  (the Calls screen carries its own "Recording 14:34" badge, so the pill would only duplicate it). */
export function recIndicatorVisible(phase: string | null | undefined, screen: string): boolean {
  return (phase === "recording" || phase === "paused") && screen !== "calls";
}

/** 754 -> "12:34"; 3725 -> "1:02:05". */
/** PURE. Whether a scrolling list is at (or within a line of) its bottom: the live transcript follows the
 *  newest line only then, so scrolling up to read is never undone by the next line arriving. */
export function atBottom(scrollHeight: number, scrollTop: number, clientHeight: number, slack = 32): boolean {
  return scrollHeight - scrollTop - clientHeight <= slack;
}

export function clockText(sec: number | null | undefined): string {
  const t = Math.max(0, Math.floor(Number(sec) || 0));
  const h = Math.floor(t / 3600);
  const m = Math.floor((t % 3600) / 60);
  const s = t % 60;
  const pad = (n: number) => String(n).padStart(2, "0");
  return h ? `${h}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`;
}

/** The meter: how many of `n` bars a 0..1 level lights. */
export function meterBars(level: number | null | undefined, n = 12): number {
  const v = Math.min(Math.max(Number(level) || 0, 0), 1);
  return Math.round(v * n);
}

/** The local calendar day "YYYY-MM-DD" of a date (the call's date, as the person lives it). */
export function localDate(d: Date = new Date()): string {
  const p = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}

/** A title when the person typed none: the meeting's, else "Call with Dana Kline", else "Call 14:03". */
export function defaultTitle(attendees: string[], meetingTitle?: string | null, now: Date = new Date()): string {
  const t = (meetingTitle ?? "").trim();
  if (t) return t;
  const people = attendees.map((a) => a.trim()).filter(Boolean);
  if (people.length === 1) return `Call with ${people[0]}`;
  if (people.length === 2) return `Call with ${people[0]} and ${people[1]}`;
  if (people.length > 2) return `Call with ${people[0]} and ${people.length - 1} others`;
  const p = (n: number) => String(n).padStart(2, "0");
  return `Call ${p(now.getHours())}:${p(now.getMinutes())}`;
}

/** "Dana Kline, Marcus Webb" typed in a box -> the names. */
export function parseAttendees(text: string): string[] {
  return Array.from(new Set((text ?? "").split(/[,;\n]/).map((s) => s.trim()).filter(Boolean))).slice(0, 30);
}

/** Why recording cannot start yet, in words — or null when it can. */
export function cannotRecord(s: Pick<RecSettings, "enabled" | "consent_ack_at" | "transcription"> | null, phase: Phase): string | null {
  if (!s) return "Loading…";
  if (phase === "stopping") return "The last recording is still being saved.";
  if (!s.enabled) return "Recording is off. Turn it on in Settings › Calls.";
  if (!s.transcription.enabled || !s.transcription.installed) return "Turn on call transcription in Settings › Calls first — a recording becomes a transcript on this Mac.";
  if (!s.consent_ack_at) return "Read the note about recording consent first.";
  return null;
}

/** What to tell the person about a track while recording. */
export function trackHint(kind: "mic" | "system", t: TrackStatus | null, elapsed: number, perms: Permissions | null): string | null {
  if (!t) return null;
  if (t.error) return t.error;
  if (kind === "mic" && perms && (perms.microphone === "denied" || perms.microphone === "restricted"))
    return "CanonGraph is not allowed to use the microphone — open System Settings to allow it.";
  if (kind === "system" && perms && !perms.system_audio_supported) return "Recording the other side needs macOS 14.4 or later.";
  if (!t.heard && elapsed >= 20)
    return kind === "mic"
      ? "Nothing heard from the microphone yet. Check that the right microphone is the system default."
      : "No sound from the Mac yet. If the call is playing, allow CanonGraph under System Audio Recording.";
  return null;
}

/** The warning beside the "Others" bar when the Mac's sound has been exact silence while a call app
 *  plays: the track is running, it just hears nothing. Null when there is nothing to say. */
export function silenceWarning(t: Pick<TrackStatus, "silent_s" | "error"> | null | undefined): string | null {
  if (!t || t.error) return null;
  const n = Math.floor(Number(t.silent_s) || 0);
  if (n <= 0) return null;
  return `No sound from the others for ${n} second${n === 1 ? "" : "s"}. Check which speaker or headset the call is using.`;
}

export interface LiveTurn { speaker: string; track: "mic" | "system"; start_s: number; text: string }

/** The live transcript as turns: consecutive segments of one track joined while under 8 s apart. */
export function liveTurns(segs: LiveSegment[]): LiveTurn[] {
  const out: LiveTurn[] = [];
  let lastEnd = -1e9;
  for (const s of [...segs].sort((a, b) => a.start_s - b.start_s)) {
    const last = out[out.length - 1];
    if (last && last.track === s.track && s.start_s - lastEnd < 8) last.text += " " + s.text;
    else out.push({ speaker: s.speaker, track: s.track, start_s: s.start_s, text: s.text });
    lastEnd = s.end_s;
  }
  return out;
}

/** The words under the live transcript: why it is behind or missing. */
export function liveLine(l: LiveTranscript | null, phase: Phase): string {
  if (!l) return phase === "idle" ? "" : "The transcript appears here about 20 seconds behind the call.";
  switch (l.state) {
    case "unavailable":
    case "waiting_memory":
      return l.note ?? "The transcript is made after the call.";
    case "off":
      return "The live transcript is off (Settings › Calls). The full transcript is made after the call.";
    default:
      if (!l.segments.length) return "Listening… the first lines appear about 20 seconds in.";
      return l.behind_chunks > 1 ? `Catching up (${l.behind_chunks} pieces behind)…` : "About 20 seconds behind the call.";
  }
}

export function summaryEmpty(s: CallSummaryBody | null | undefined): boolean {
  if (!s) return true;
  return !s.takeaways?.length && !s.overview?.length && !s.context?.length && !s.positions?.length && !s.topics?.length && !s.highlights.length && !s.decisions.length && !s.action_items.length && !s.figures.length && !s.open_questions.length;
}

export function layoutLabel(k: string | null | undefined): string {
  return LAYOUTS.find((l) => l.key === k)?.label ?? "Auto";
}

/** "Claude (haiku) · $0.01" / "Rules on this Mac". */
export function summarySource(s: Pick<CallSummary, "engine" | "model" | "cost_usd"> & { provider_label?: string }): string {
  if (s.engine !== "rules") {
    const cost = typeof s.cost_usd === "number" && s.cost_usd > 0 ? ` · $${s.cost_usd.toFixed(s.cost_usd < 0.1 ? 3 : 2)}` : "";
    return `Written by ${s.provider_label ?? "Claude"}${s.model ? ` (${s.model})` : ""}${cost}`;
  }
  return "Written by plain rules, on this Mac";
}

/** An action item's owner and due date, as they read under it. */
export function ownerDue(i: SummaryItem): string {
  return [i.owner ?? "", i.due ?? ""].filter((x) => x && x.trim()).join(" · ");
}

/** The note list sorted by when in the call it was written. */
export function notesOrdered(notes: RecNote[]): RecNote[] {
  return [...notes].sort((a, b) => a.at_s - b.at_s);
}

/** A pending (stopped, never transcribed) recording, as one line. */
export function pendingLine(m: Pick<SessionManifest, "title" | "duration_s" | "state" | "local_date">): string {
  const bits = [m.local_date ?? "", m.duration_s ? clockText(m.duration_s) : "", m.state === "interrupted" ? "interrupted (the app quit)" : "not transcribed yet"];
  return `${m.title || "Call"} — ${bits.filter(Boolean).join(" · ")}`;
}

/** The first-use notice: laws differ, the person is responsible, and what stays on the Mac. */
export const CONSENT_POINTS = [
  "Recording laws differ by place. In some (several US states, much of Europe) everyone on the call must agree before you record — not just you.",
  "Tell the people on the call that you are recording, every time. You can tick “I've told the participants” on each call; it is kept with the call.",
  "CanonGraph records your microphone and the sound your Mac plays. No bot joins the meeting, and the others see no sign of the recording, so telling them is on you.",
  "The audio and the transcript stay on this Mac. The audio is deleted once the transcript is made unless you choose to keep it. The only thing that can leave the Mac is the transcript and your notes, sent to the provider you choose in Settings › Calls to write the summary — and only after you have seen what is sent and agreed.",
];
